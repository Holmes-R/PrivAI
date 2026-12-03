from functools import partial
from time import monotonic

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from feedback_app.models import ChatHistory, GlobalQuestion
from rest_framework import generics, permissions, serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import SAFE_METHODS, BasePermission, IsAuthenticated
from rest_framework.response import Response

from . import generation, rag
from .access import (
    accessible_document,
    accessible_documents,
    active_documents,
    sources_allow_cloud,
    can_edit_document,
    cloud_allowed_for_documents,
    document_role,
    document_still_current,
    documents_still_current,
)
from .citations import validate_citations
from .generation_cache import generation_key, get_generation, set_generation
from .metrics import record_generation
from .pagination import StablePageNumberPagination
from .queries import with_job_state
from .retrieval import retrieve, still_active
from .serializers import DocumentSerializer
from .state import document_state
from .text_cache import effective_revision, ensure_document_text, ensure_document_texts
from .vector_store import get_user_collection


class DocumentAccessPermission(BasePermission):
    """Viewers can read; editors and owners can mutate documents."""

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return bool(document_role(request.user, obj))
        return can_edit_document(request.user, obj)


class DocumentListCreateView(generics.ListCreateAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]
    pagination_class = StablePageNumberPagination

    def get_queryset(self):
        return with_job_state(
            DocumentSerializer.authorized_queryset(self.request.user)
        ).order_by("-created_at", "-pk")

    def perform_create(self, serializer):
        serializer.save()


class DocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated, DocumentAccessPermission]

    def get_queryset(self):
        return with_job_state(DocumentSerializer.authorized_queryset(self.request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def search_documents(request):
    query = request.data.get("query", "")
    if not isinstance(query, str) or not query.strip() or len(query) > 2000:
        return Response({"error": "query required"}, status=400)

    hits = still_active(
        retrieve(
            request.user.pk,
            query,
            5,
            active_documents(request.user),
        ),
        request.user,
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


def generation_response(mode, prepare, action, deadline, cloud_allowed=None):
    try:
        text, sources = generation.generate(
            mode, prepare, deadline, action=action, cloud_allowed=cloud_allowed
        )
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
        doc = get_object_or_404(accessible_documents(request.user), pk=doc_id)
        history = list(
            ChatHistory.objects.filter(user=request.user, document=doc)
            .order_by("-created_at", "-pk")
            .values_list("question", "answer")[:3]
        )
    question = params["question"]
    active = active_documents(request.user, doc_id)
    response = generation_response(
        params["mode"],
        lambda: rag.question_input(
            request.user, question, params["n_results"], active, history
        ),
        "answer",
        deadline,
        cloud_allowed=lambda data: sources_allow_cloud(request.user, data.sources),
    )
    if (
        response.status_code == 200
        and still_active(response.data["sources"], request.user)
        != response.data["sources"]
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
            doc = (
                accessible_documents(request.user)
                .select_for_update()
                .filter(pk=doc_id)
                .first()
            )
            expected = active.get(doc_id)
            current = (
                active_documents(request.user, doc_id).get(doc_id)
                if doc is not None
                else None
            )
            if (
                doc is None
                or expected is None
                or current is None
                or current[0] != expected[0]
            ):
                return Response(
                    {
                        "outcome": "no_evidence",
                        "detail": "Access or the indexed document changed. Ask again.",
                    },
                    status=409,
                )
            row = ChatHistory.objects.create(
                user=request.user,
                document=doc,
                question=question,
                answer=response.data["answer"],
                sources=response.data.get("citations", response.data["sources"]),
            )
            response.data["history_id"] = row.pk
            response.data["report_url"] = reverse("report-answer", args=[row.pk])
    elif response.status_code == 200:
        row = GlobalQuestion.objects.create(user=request.user, question=question, sources=[
            {key: source[key] for key in ("document_id", "revision", "chunk_id")}
            for source in response.data["sources"]
        ])
        response.data["report_url"] = reverse("report-global", args=[row.pk])
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def preview_document(request, doc_id):
    doc = accessible_document(request.user, doc_id)
    if doc is None:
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
    doc = accessible_document(request.user, doc_id)
    if doc is None:
        raise Http404
    if doc.active_revision is None:
        return Response(
            {
                "outcome": "source_unavailable",
                "detail": "This source is not available.",
            },
            status=410,
        )
    try:
        result = get_user_collection(doc.user_id).get(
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
    if not document_still_current(request.user, doc, revision):
        raise Http404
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
            accessible_documents(request.user).order_by("-created_at", "-pk")[
                : settings.GLOBAL_SUGGESTION_DOCS
            ]
        )
        if mode == "cloud" and not cloud_allowed_for_documents(docs):
            return Response({"outcome": "policy_denied", "detail": "Cloud generation is disabled."}, status=403)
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
        doc = get_object_or_404(accessible_documents(request.user), pk=doc_id)
        revision = effective_revision(doc)
        docs = [doc]
        if mode == "cloud" and not cloud_allowed_for_documents(docs):
            return Response({"outcome": "policy_denied", "detail": "Cloud generation is disabled."}, status=403)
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

    def authorized_input():
        from django.db import connections
        try:
            if not guard():
                raise generation.GenerationError("no_evidence")
            return prepare()
        finally:
            connections["default"].close()
    def cloud_permission(data):
        from django.db import connections
        try:
            return guard() and cloud_allowed_for_documents(docs)
        finally:
            connections["default"].close()

    response = generation_response(mode, authorized_input, action, deadline, cloud_permission)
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
    doc = get_object_or_404(accessible_documents(request.user), file=filename)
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
        docs = accessible_documents(request.user).filter(pk=doc_id, revision=revision)
        if request.method == "POST":
            docs = docs.select_for_update()
        doc = get_object_or_404(docs)
        if request.method == "POST" and not can_edit_document(request.user, doc):
            return Response(status=403)
        jobs = RevisionWork.objects.filter(document_id=doc.pk, revision=revision, owner_id=doc.user_id,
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
