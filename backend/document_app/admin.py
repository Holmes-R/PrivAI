from django import forms
from django.contrib import admin
from django.core.files.uploadedfile import UploadedFile

from .lifecycle import submit
from .models import Document
from .uploads import read_upload


class AdminDocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = "__all__"

    def clean(self):
        data = super().clean()
        upload = data.get("file")
        if isinstance(upload, UploadedFile):
            read_upload(upload, data.get("file_type"))
        elif data.get("file_type") in ("pdf", "docx", "txt") and (
            not self.instance.pk
            or "file_type" in self.changed_data
            or "file" in self.changed_data
        ):
            self.add_error("file", "Supply a replacement file.")
        return data


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    form = AdminDocumentForm
    readonly_fields = (
        "sharepoint_item",
        "revision",
        "content_hash",
        "active_revision",
        "ingestion_status",
        "chunk_count",
        "failure_reason",
    )

    def get_queryset(self, request):
        # Imported files are managed by sync and served through the ACL-aware API.
        return super().get_queryset(request).filter(sharepoint_item__isnull=True)

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (("user", "workspace") if obj else ())

    def save_model(self, request, obj, form, change):
        values = {
            key: getattr(obj, key) for key in ("title", "remote_id", "remote_url")
        }
        if not change and obj.workspace_id:
            values["workspace_id"] = obj.workspace_id
        if isinstance(form.cleaned_data.get("file"), UploadedFile):
            values.update(file=form.cleaned_data["file"], file_type=obj.file_type)
        elif not change:
            values["file_type"] = obj.file_type
        saved = submit(obj.user, values, obj.pk if change else None)
        obj.pk = saved.pk
        obj.refresh_from_db()
