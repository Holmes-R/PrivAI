from document_app.models import Document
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
            for row in Document.objects.filter(
                user=self.request.user, pk__in=document_ids
            ).values("pk", "active_revision", "title")
        }
        return context

    def get_queryset(self):
        document_id = self.request.query_params.get("document_id")
        qs = ChatHistory.objects.filter(user=self.request.user)
        if document_id:
            qs = qs.filter(document_id=document_id)
        # Newest first, with a deterministic tie-breaker for stable pages.
        return qs.order_by("-created_at", "-pk")
