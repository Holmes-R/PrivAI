from functools import partial
from time import monotonic

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from feedback_app.models import ChatHistory
from rest_framework import generics, permissions, serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import generation, rag
from .citations import validate_citations
from .generation_cache import generation_key, get_generation, set_generation
from .metrics import record_generation
from .models import Document
from .pagination import StablePageNumberPagination
from .queries import with_job_state
from .retrieval import active_documents, retrieve, still_active
from .serializers import DocumentSerializer
from .state import document_state
from .text_cache import effective_revision, ensure_document_text, ensure_document_texts
from .vector_store import get_user_collection


class DocumentListCreateView(generics.ListCreateAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    pagination_class = StablePageNumberPagination

    def get_queryset(self):
        return with_job_state(
            Document.objects.filter(user=self.request.user)
        ).order_by("-created_at", "-pk")

    def perform_create(self, serializer):
        serializer.save()


class DocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return with_job_state(Document.objects.filter(user=self.request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def search_documents(request):
    query = request.data.get("query", "")
    if not query:
        return Response({"error": "query required"}, status=400)

    hits = still_active(
        retrieve(request.user.pk, query, 5, active_documents(request.user.pk)),
        request.user.pk,
    )
    return Response(
        {
            "results": hits,
            "metric": hits[0]["metric"] if hits else settings.RETRIEVAL_METRIC,
        }
    )


class ModeSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=("local", "cloud"), default="local")


class QuestionSerializer(ModeSerializer):
    question = serializers.CharField(max_length=2000)
    n_results = serializers.IntegerField(min_value=1, max_value=10, default=5)
    document_id = serializers.IntegerField(
        min_value=1, max_value=2**31 - 1, required=False, allow_null=True
    )

    def validate_question(self, value):
        if not isinstance(self.initial_data["question"], str):
            raise serializers.ValidationError("Enter a text question.")
        return value


ERRORS = {
    "no_evidence": (422, "No document evidence is available for this action."),
    "policy_denied": (403, "Cloud generation is disabled for this deployment."),
    "provider_unavailable": (503, "The generation provider is unavailable."),
    "timeout": (504, "Generation exceeded the request deadline."),
}


def document_still_current(user, doc, revision):
    """Re-check ownership and the readable revision after any cache lookup."""
    current = (
        Document.objects.filter(pk=doc.pk, user=user)
        .only("pk", "active_revision", "revision")
        .first()
    )
    return current is not None and effective_revision(current) == revision


def documents_still_current(user, docs):
    ids = [doc.pk for doc in docs]
    current = {
        row.pk: effective_revision(row)
        for row in Document.objects.filter(pk__in=ids, user=user).only(
            "pk", "active_revision", "revision"
        )
    }
    return all(current.get(doc.pk) == effective_revision(doc) for doc in docs)


def generation_response(mode, prepare, action, deadline):
    try:
        text, sources = generation.generate(mode, prepare, deadline, action=action)
    except generation.GenerationError as exc:
        record_generation(action, mode, exc.outcome)
        status, detail = ERRORS[exc.outcome]
        return Response(
            {"outcome": exc.outcome, "detail": detail, "mode": mode}, status=status
        )
    record_generation(action, mode, "success")
    data = {"outcome": "success", "mode": mode}
    if action == "answer":
        data.update(
            answer=text,
            sources=sources,
            citations=sources,
            citation_validation=validate_citations(text, sources),
        )
    elif action == "summary":
        data["summary"] = text
    else:
        data["questions"] = rag.questions_from_lines(
            text, 6 if action == "global" else 4
        )
    return Response(data)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def ask_documents(request):
    deadline = monotonic() + settings.GENERATION_TIMEOUT_SECONDS
    serializer = QuestionSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    params = serializer.validated_data
    doc_id = params.get("document_id")
    history = []
    if doc_id is not None:
        doc = get_object_or_404(Document, pk=doc_id, user=request.user)
        history = list(
            ChatHistory.objects.filter(user=request.user, document=doc)
            .order_by("-created_at", "-pk")
            .values_list("question", "answer")[:3]
        )
    question = params["question"]
    owner_id = request.user.pk
    active = active_documents(owner_id, doc_id)
    response = generation_response(
        params["mode"],
        lambda: rag.question_input(
            owner_id, question, params["n_results"], active, history
        ),
        "answer",
        deadline,
    )
    if (
        response.status_code == 200
        and still_active(response.data["sources"], owner_id) != response.data["sources"]
    ):
        return Response(
            {
                "outcome": "no_evidence",
                "detail": "The indexed documents changed. Ask again.",
            },
            status=409,
        )
    if doc_id is not None and response.status_code == 200:
        with transaction.atomic():
            doc = get_object_or_404(
                Document.objects.select_for_update(), pk=doc_id, user=request.user
            )
            if doc.active_revision != active[doc.pk][0]:
                return Response(
                    {
                        "outcome": "no_evidence",
                        "detail": "The indexed document changed. Ask again.",
                    },
                    status=409,
                )
            ChatHistory.objects.create(
                user=request.user,
                document=doc,
                question=question,
                answer=response.data["answer"],
                sources=response.data.get("citations", response.data["sources"]),
            )
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def preview_document(request, doc_id):
    try:
        doc = Document.objects.get(id=doc_id, user=request.user)
    except Document.DoesNotExist:
        return Response({"error": "not found"}, status=404)

    if "revision" in request.query_params and request.query_params["revision"] != str(
        doc.active_revision
    ):
        raise Http404
    if not doc.file:
        return Response(
            {"error": "no file", "state": document_state(doc)}, status=400
        )

    revision = effective_revision(doc)
    try:
        text, word_count = ensure_document_text(doc, revision)
        if not document_still_current(request.user, doc, revision):
            raise Http404
        return Response(
            {
                "title": doc.title,
                "file_type": doc.file_type,
                "content": text[:5000],
                "word_count": word_count,
                "chunk_count": doc.chunk_count,
                "indexed": bool(doc.chunk_count)
                or (doc.active_revision == 0 and doc.chunk_count is None),
                "state": document_state(doc),
                "ingestion_status": doc.ingestion_status,
                "active_revision": doc.active_revision,
                "revision": doc.revision,
            }
        )
    except (OSError, ValueError, ValidationError):
        return Response({"detail": "Document preview unavailable."}, status=503)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def source_passage(request, doc_id, chunk_id):
    """Open one authorized passage behind a citation."""
    doc = get_object_or_404(Document, pk=doc_id, user=request.user)
    if doc.active_revision is None:
        return Response(
            {
                "outcome": "source_unavailable",
                "detail": "This source is not available.",
            },
            status=410,
        )
    try:
        result = get_user_collection(request.user.pk).get(
            ids=[chunk_id], include=["documents", "metadatas"]
        ) or {}
    except Exception:  # noqa: BLE001 - the index may be down; do not leak details
        return Response(
            {
                "outcome": "source_unavailable",
                "detail": "The source index is unavailable.",
            },
            status=503,
        )
    ids = result.get("ids") or []
    if not ids:
        return Response(
            {
                "outcome": "source_removed",
                "detail": "This passage was removed when the document changed.",
            },
            status=410,
        )
    meta = (result.get("metadatas") or [{}])[0] or {}
    owner = meta.get("doc_id", meta.get("document_id"))
    try:
        revision = int(meta.get("revision", 0))
    except (TypeError, ValueError):
        revision = 0
    if owner != doc.pk:
        raise Http404
    if revision != doc.active_revision:
        return Response(
            {
                "outcome": "source_superseded",
                "detail": "This passage belongs to an older document revision.",
            },
            status=410,
        )
    text = (result.get("documents") or [""])[0] or ""
    return Response(
        {
            "document_id": doc.pk,
            "revision": revision,
            "chunk_id": chunk_id,
            "title": doc.title,
            "page": meta.get("page"),
            "section": meta.get("section") or "",
            "excerpt": text[:4000],
            "open_url": reverse("document-preview", args=[doc.pk])
            + f"?revision={revision}",
        }
    )


def document_generation(request, action, doc_id=None):
    deadline = monotonic() + settings.GENERATION_TIMEOUT_SECONDS
    serializer = ModeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    mode = serializer.validated_data["mode"]
    user_id = request.user.pk

    if doc_id is None:
        docs = list(
            Document.objects.filter(user=request.user).order_by("-created_at", "-pk")[
                : settings.GLOBAL_SUGGESTION_DOCS
            ]
        )
        revisions = [f"{doc.pk}:{effective_revision(doc)}" for doc in docs]
        key = generation_key(
            user_id=user_id,
            action="global",
            mode=mode,
            revisions=revisions,
            extra={
                "input_chars": settings.GLOBAL_SUGGESTION_INPUT_CHARS,
                "titles": [doc.title for doc in docs],
            },
        )
        cached = get_generation(key)
        if cached is not None and documents_still_current(request.user, docs):
            record_generation("global", mode, "cache_hit")
            return Response(cached)
        texts = ensure_document_texts(docs)
        prepare = partial(rag.global_suggestions_input, docs, texts)

        def guard():
            return documents_still_current(request.user, docs)

    else:
        doc = get_object_or_404(Document, pk=doc_id, user=request.user)
        revision = effective_revision(doc)
        input_chars = (
            settings.SUMMARY_INPUT_CHARS
            if action == "summary"
            else settings.SUGGESTION_INPUT_CHARS
        )
        key = generation_key(
            user_id=user_id,
            action=action,
            mode=mode,
            revisions=[f"{doc.pk}:{revision}"],
            extra={"input_chars": input_chars},
        )
        cached = get_generation(key)
        if cached is not None and document_still_current(request.user, doc, revision):
            record_generation(action, mode, "cache_hit")
            return Response(cached)
        text, _ = ensure_document_text(doc, revision)
        prepare = partial(rag.document_input, doc, action, text)

        def guard():
            return document_still_current(request.user, doc, revision)

    response = generation_response(mode, prepare, action, deadline)
    if response.status_code == 200:
        if not guard():
            return Response(
                {
                    "outcome": "no_evidence",
                    "detail": "The document changed. Try again.",
                },
                status=409,
            )
        set_generation(key, response.data)
    return response


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def summarize_document_view(request, doc_id):
    return document_generation(request, "summary", doc_id)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def suggest_global_view(request):
    return document_generation(request, "global")


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def suggest_questions_view(request, doc_id):
    return document_generation(request, "suggest", doc_id)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def download_document(request, filename):
    doc = get_object_or_404(Document, user=request.user, file=filename)
    try:
        stream = doc.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    return FileResponse(
        stream, as_attachment=True, content_type="application/octet-stream"
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def ingestion_job(request, doc_id, revision):
    from django.utils import timezone

    from .models import RevisionWork
    from .tasks import dispatch_after_commit

    with transaction.atomic():
        docs = Document.objects.filter(pk=doc_id, user=request.user, revision=revision)
        if request.method == "POST":
            docs = docs.select_for_update()
        doc = get_object_or_404(docs)
        jobs = RevisionWork.objects.filter(document_id=doc.pk, revision=revision, owner_id=request.user.pk,
                                          cleanup=False)
        if request.method == "POST":
            if not jobs.filter(state="failed", payload__isnull=False).update(
                attempts=0, state="queued", claim_token=None, lease_until=None, started_at=None, finished_at=None,
                completed_chunks=0, total_chunks=0, publish_after=timezone.now()):
                return Response({"detail": "Only failed revisions can be retried."}, status=409)
            doc.ingestion_status = "processing"
            doc.failure_reason = ""
            doc.save(update_fields=["ingestion_status", "failure_reason"])
            dispatch_after_commit(jobs.values_list("pk", flat=True).get())
        job = get_object_or_404(jobs.values("state", "attempts", "completed_chunks", "total_chunks",
                                            "started_at", "finished_at"))
        return Response({**job, "revision": revision, "failure_reason": doc.failure_reason},
                        status=202 if request.method == "POST" else 200)
