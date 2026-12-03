from django.shortcuts import get_object_or_404, redirect
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .models import GlobalQuestion, QualityReport
from document_app.access import accessible_documents
from document_app.pagination import StablePageNumberPagination
from rest_framework import generics, permissions

from .models import ChatHistory
from .serializers import ChatHistorySerializer


class ChatHistoryListView(generics.ListAPIView):
    serializer_class = ChatHistorySerializer
    permission_classes = [permissions.IsAuthenticated]
    pagination_class = StablePageNumberPagination

    def get_serializer_context(self):
        context = super().get_serializer_context()
        page = getattr(getattr(self, "paginator", None), "page", None)
        if page is not None:
            document_ids = {row.document_id for row in page}
        else:
            document_ids = ChatHistory.objects.filter(
                user=self.request.user
            ).values_list("document_id", flat=True)
        context["documents"] = {
            row["pk"]: {"revision": row["active_revision"], "title": row["title"]}
            for row in accessible_documents(self.request.user)
            .filter(pk__in=document_ids)
            .values("pk", "active_revision", "title")
        }
        return context

    def get_queryset(self):
        document_id = self.request.query_params.get("document_id")
        qs = ChatHistory.objects.filter(
            user=self.request.user, document__in=accessible_documents(self.request.user)
        )
        if document_id:
            qs = qs.filter(document_id=document_id)
        # Newest first, with a deterministic tie-breaker for stable pages.
        return qs.order_by("-created_at", "-pk")


@api_view(["POST"])
def report_answer(request, pk, global_question=False):
    if global_question:
        row = get_object_or_404(GlobalQuestion, pk=pk, user=request.user)
    else:
        row = get_object_or_404(
            ChatHistory,
            pk=pk,
            user=request.user,
            document__in=accessible_documents(request.user),
        )
    chunk = request.data.get("chunk_id")
    reason = request.data.get("reason")
    source = next(
        (
            s
            for s in row.sources
            if isinstance(s, dict)
            and s.get("chunk_id") == chunk
            and (global_question or s.get("document_id") == row.document_id)
        ),
        None,
    )
    if not (
        source and chunk and isinstance(reason, str) and 0 < len(reason.strip()) <= 500
    ):
        return Response(
            {
                "detail": "Choose a cited passage and enter a reason up to 500 characters."
            },
            status=400,
        )
    document = get_object_or_404(
        accessible_documents(request.user), pk=source["document_id"]
    )
    reference = {"global_question": row} if global_question else {"history": row}
    report = QualityReport.objects.create(
        document=document,
        **reference,
        chunk_id=chunk,
        revision=source["revision"],
        reason=reason.strip(),
    )
    return Response({"id": report.pk}, status=201)


@api_view(["POST"])
def resolve_report(request, pk):
    report = get_object_or_404(QualityReport.reviewable(request.user), pk=pk)
    report.resolved = True
    report.save(update_fields=["resolved"])
    return redirect("workspaces")
