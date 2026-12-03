from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.urls import reverse
from rest_framework import serializers

from django.db.models import F

from .access import accessible_documents
from .lifecycle import submit
from .models import Document
from .state import document_state


class DocumentSerializer(serializers.ModelSerializer):
    workspace_name = serializers.CharField(source="workspace.name", read_only=True)
    role = serializers.CharField(read_only=True)

    @staticmethod
    def authorized_queryset(user):
        return accessible_documents(user).select_related("workspace").annotate(role=F("workspace__memberships__role"))

    workspace = serializers.IntegerField(source="workspace_id", min_value=1, required=False)
    file_type = serializers.ChoiceField(choices=["pdf", "txt", "docx"])
    file = serializers.FileField(required=False, use_url=False)

    def to_representation(self, instance):
        # Never issue a public/presigned object-store URL for a private file.
        data = super().to_representation(instance)
        if instance.sharepoint_item_id:
            data["role"] = "viewer"
        if instance.file:
            path = reverse("document-download", args=[instance.file.name])
            data["file"] = self.context["request"].build_absolute_uri(path)
        return data

    job_url = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()
    retryable = serializers.SerializerMethodField()
    job_state = serializers.SerializerMethodField()
    job_completed_chunks = serializers.SerializerMethodField()
    job_total_chunks = serializers.SerializerMethodField()

    def get_job_url(self, obj):
        return reverse("ingestion-job", args=[obj.pk, obj.revision])

    def get_state(self, obj):
        return document_state(obj)

    def get_retryable(self, obj):
        return bool(getattr(obj, "job_retryable", False))

    def get_job_state(self, obj):
        return getattr(obj, "job_state", None)

    def get_job_completed_chunks(self, obj):
        return getattr(obj, "job_completed_chunks", None) or 0

    def get_job_total_chunks(self, obj):
        return getattr(obj, "job_total_chunks", None) or 0

    class Meta:
        model = Document
        fields = [
            "id",
            "workspace",
            "workspace_name",
            "role",
            "title",
            "file_type",
            "file",
            "remote_id",
            "remote_url",
            "created_at",
            "updated_at",
            "revision",
            "active_revision",
            "content_hash",
            "ingestion_status",
            "failure_reason",
            "chunk_count",
            "chunk_format",
            "job_url",
            "state",
            "retryable",
            "job_state",
            "job_completed_chunks",
            "job_total_chunks",
        ]
        read_only_fields = [
            f for f in fields if f not in ("title", "file_type", "file", "workspace")
        ]

    def validate(self, attrs):
        if "file" not in attrs and (self.instance is None or "file_type" in attrs):
            raise serializers.ValidationError(
                {"file": "A file is required for this upload."}
            )
        return attrs

    def update(self, instance, validated_data):
        try:
            doc = submit(
                self.context["request"].user,
                validated_data,
                instance.pk if instance else None,
            )
            return self.authorized_queryset(self.context["request"].user).get(pk=doc.pk)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"file": exc.messages}) from exc
        except Document.DoesNotExist as exc:
            raise Http404 from exc

    def create(self, validated_data):
        return self.update(None, validated_data)
