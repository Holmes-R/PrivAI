from document_app.citations import normalize_history_source
from rest_framework import serializers

from .models import ChatHistory


class ChatHistorySerializer(serializers.ModelSerializer):
    sources = serializers.SerializerMethodField()

    def get_sources(self, row):
        documents = self.context.get("documents", {})
        normalized = (
            normalize_history_source(source, documents) for source in row.sources
        )
        return [source for source in normalized if source is not None]

    class Meta:
        model = ChatHistory
        fields = ["id", "document", "question", "answer", "sources", "created_at"]
        read_only_fields = ["id", "created_at"]
