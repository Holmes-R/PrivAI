from rest_framework import serializers
from .models import ChatHistory


class ChatHistorySerializer(serializers.ModelSerializer):
    sources = serializers.SerializerMethodField()

    def get_sources(self, row):
        # Legacy saved sources refer to revision zero. Keep the conversation itself.
        current = self.context.get("active_revisions", {})
        return [
            s
            for s in row.sources
            if isinstance(s, dict)
            and s.get("document_id") in current
            and current[s["document_id"]] == s.get("revision", 0)
        ]

    class Meta:
        model = ChatHistory
        fields = ["id", "document", "question", "answer", "sources", "created_at"]
        read_only_fields = ["id", "created_at"]
