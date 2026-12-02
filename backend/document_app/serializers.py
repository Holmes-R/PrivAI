from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from django.urls import reverse
from rest_framework import serializers

from .lifecycle import submit
from .models import Document


class DocumentSerializer(serializers.ModelSerializer):
    file_type = serializers.ChoiceField(choices=["pdf", "txt", "docx"])
    file = serializers.FileField(required=False, use_url=False)

    def to_representation(self, instance):
        # Never issue a public/presigned object-store URL for a private file.
        data = super().to_representation(instance)
        if instance.file:
            path = reverse("document-download", args=[instance.file.name])
            data["file"] = self.context["request"].build_absolute_uri(path)
        return data

    job_url = serializers.SerializerMethodField()

    def get_job_url(self, obj):
        return reverse("ingestion-job", args=[obj.pk, obj.revision])

    class Meta:
        model = Document
        fields = [
            "id",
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
        ]
        read_only_fields = [
            f for f in fields if f not in ("title", "file_type", "file")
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
            doc.refresh_from_db()
            return doc
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"file": exc.messages}) from exc
        except Document.DoesNotExist as exc:
            raise Http404 from exc

    def create(self, validated_data):
        return self.update(None, validated_data)
