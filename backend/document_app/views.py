import os
from time import monotonic
from django.db import transaction
from functools import partial
from django.conf import settings
from rest_framework import serializers
from feedback_app.models import ChatHistory
from . import generation, rag
import logging
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from .models import Document
from .serializers import DocumentSerializer
from .vector_store import get_embedding_model, get_user_collection
from .utils import extract_text_from_file

logger = logging.getLogger(__name__)


class DocumentListCreateView(generics.ListCreateAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get_queryset(self):
        return Document.objects.filter(user=self.request.user).order_by("-created_at")

    def perform_create(self, serializer):
        serializer.save()


class DocumentDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = DocumentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Document.objects.filter(user=self.request.user)

    def perform_destroy(self, instance):
        user_id = instance.user.id
        doc_id = instance.id
        try:
            collection = get_user_collection(user_id)
            all_ids = collection.get(where={"document_id": doc_id})["ids"]
            if all_ids:
                collection.delete(ids=all_ids)
                logger.info(f"Deleted {len(all_ids)} chunks for doc {doc_id}")
        except Exception as e:
            logger.warning(f"Vector cleanup failed for doc {doc_id}: {e}")
        if instance.file and os.path.isfile(instance.file.path):
            os.remove(instance.file.path)
        instance.delete()


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def search_documents(request):
    query = request.data.get("query", "")
    if not query:
        return Response({"error": "query required"}, status=400)

    model = get_embedding_model()
    query_emb = model.encode([query]).tolist()

    collection = get_user_collection(request.user.id)
    results = collection.query(
        query_embeddings=query_emb,
        n_results=5,
        include=["documents", "metadatas", "distances"]
    )

    hits = []
    for doc, meta, dist in zip(
        results["documents"][0], results["metadatas"][0], results["distances"][0]
    ):
        hits.append(
            {
                "text": doc,
                "title": meta["title"],
                "document_id": meta["document_id"],
                "score": round(1 - dist, 4),
            }
        )

    return Response({"results": hits})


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


def generation_response(mode, prepare, action, deadline):
    try:
        text, sources = generation.generate(mode, prepare, deadline)
    except generation.GenerationError as exc:
        status, detail = ERRORS[exc.outcome]
        return Response(
            {"outcome": exc.outcome, "detail": detail, "mode": mode}, status=status
        )
    data = {"outcome": "success", "mode": mode}
    if action == "answer":
        data.update(answer=text, sources=sources)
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
    response = generation_response(
        params["mode"],
        lambda: rag.question_input(
            owner_id, question, params["n_results"], doc_id, history
        ),
        "answer",
        deadline,
    )
    if doc_id is not None and response.status_code == 200:
        with transaction.atomic():
            doc = get_object_or_404(
                Document.objects.select_for_update(), pk=doc_id, user=request.user
            )
            ChatHistory.objects.create(
                user=request.user,
                document=doc,
                question=question,
                answer=response.data["answer"],
                sources=response.data["sources"],
            )
    return response


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def preview_document(request, doc_id):
    try:
        doc = Document.objects.get(id=doc_id, user=request.user)
    except Document.DoesNotExist:
        return Response({"error": "not found"}, status=404)

    if not doc.file:
        return Response({"error": "no file"}, status=400)

    try:
        text = extract_text_from_file(doc.file.path, doc.file_type)
        collection = get_user_collection(request.user.id)
        chunks_count = len(collection.get(where={"document_id": doc_id}).get("ids", []))
        return Response(
            {
                "title": doc.title,
                "file_type": doc.file_type,
                "content": text[:5000],
                "word_count": len(text.split()),
                "chunk_count": chunks_count,
                "indexed": chunks_count > 0,
            }
        )
    except Exception as e:
        logger.error(f"Preview failed: {e}")
        return Response({"error": str(e)}, status=500)


def document_generation(request, action, doc_id=None):
    deadline = monotonic() + settings.GENERATION_TIMEOUT_SECONDS
    serializer = ModeSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    if doc_id is None:
        docs = list(
            Document.objects.filter(user=request.user).order_by("-created_at", "-pk")[
                :8
            ]
        )
        prepare = partial(rag.global_suggestions_input, docs)
    else:
        doc = get_object_or_404(Document, pk=doc_id, user=request.user)
        prepare = partial(rag.document_input, doc, action)
    return generation_response(
        serializer.validated_data["mode"], prepare, action, deadline
    )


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
    return FileResponse(stream, as_attachment=True, content_type="application/octet-stream")
