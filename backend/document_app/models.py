from django.conf import settings
from django.db import models
from django.utils import timezone

User = settings.AUTH_USER_MODEL


class Document(models.Model):
    FILE_TYPE_CHOICES = [
        ("pdf", "PDF"),
        ("txt", "Text"),
        ("docx", "Word"),
        ("gdoc", "Google Doc"),
        ("notion", "Notion Page"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="documents")
    workspace = models.ForeignKey(
        "auth_app.Workspace",
        on_delete=models.CASCADE,
        related_name="documents",
    )
    sharepoint_item = models.OneToOneField("SharePointItem", null=True, blank=True, on_delete=models.CASCADE, related_name="document")
    title = models.CharField(max_length=255)
    file = models.FileField(
        upload_to="documents/%Y/%m/%d/",
        blank=True,
        null=True,
        help_text="Local file (pdf/txt/docx). Leave empty for remote sync.",
    )
    file_type = models.CharField(max_length=10, choices=FILE_TYPE_CHOICES)
    remote_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        help_text="Google Drive file ID or Notion page ID",
    )
    remote_url = models.URLField(blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    revision = models.PositiveIntegerField(default=1)
    content_hash = models.CharField(max_length=64, blank=True)
    ingestion_status = models.CharField(
        max_length=16,
        default="processing",
        choices=[(s, s) for s in ("legacy", "processing", "ready", "failed")],
    )
    active_revision = models.PositiveIntegerField(null=True, blank=True)
    chunk_count = models.PositiveIntegerField(null=True, blank=True)
    chunk_format = models.PositiveSmallIntegerField(default=0)
    failure_reason = models.CharField(max_length=96, blank=True)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.workspace_id:
            from auth_app.workspaces import personal_workspace
            self.workspace = personal_workspace(self.user)
        return super().save(*args, **kwargs)

    class Meta:
        db_table = "documents"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} ({self.get_file_type_display()})"


class DocumentText(models.Model):
    """Extracted text reused by preview and generation for one revision."""

    document = models.ForeignKey(
        Document, on_delete=models.CASCADE, related_name="extracted_texts"
    )
    revision = models.PositiveIntegerField()
    text = models.TextField()
    word_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "document_texts"
        constraints = [
            models.UniqueConstraint(
                fields=["document", "revision"], name="one_text_per_doc_revision"
            )
        ]

    def __str__(self):
        return f"text for document {self.document_id} revision {self.revision}"


class RevisionWork(models.Model):
    # Deliberately independent of both parent rows for post-delete cleanup.
    owner_id = models.BigIntegerField()
    document_id = models.BigIntegerField()
    revision = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now)
    filename = models.CharField(max_length=255, blank=True)
    file_type = models.CharField(max_length=10)
    # Durable input until the file and vectors have been published.
    payload = models.BinaryField(null=True)
    cleanup = models.BooleanField(default=False, db_index=True)

    state = models.CharField(max_length=12, default="queued", db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    completed_chunks = models.PositiveIntegerField(default=0)
    total_chunks = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    lease_until = models.DateTimeField(null=True)
    claim_token = models.UUIDField(null=True)
    publish_after = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["document_id", "revision"], name="one_work_per_doc_revision"
            )
        ]


class SharePointLibrary(models.Model):
    workspace = models.OneToOneField("auth_app.Workspace", on_delete=models.CASCADE, related_name="sharepoint")
    administrator = models.ForeignKey(User, on_delete=models.CASCADE)
    tenant_id = models.UUIDField()
    drive_id = models.CharField(max_length=255, unique=True)
    cursor = models.TextField(blank=True)
    scan = models.UUIDField(null=True)
    last_success = models.DateTimeField(null=True)
    next_run = models.DateTimeField(default=timezone.now)
    claim = models.UUIDField(null=True)
    state = models.CharField(max_length=16, default="queued")
    error = models.CharField(max_length=100, blank=True)


class SharePointItem(models.Model):
    library = models.ForeignKey(SharePointLibrary, related_name="items", on_delete=models.CASCADE)
    item_id = models.CharField(max_length=255)
    parent_id = models.CharField(max_length=255, blank=True)
    etag = models.CharField(max_length=512)
    local_revision = models.PositiveIntegerField(default=0)
    seen = models.UUIDField(null=True)
    acl_checked = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["library", "item_id"], name="one_sharepoint_item")]


class SharePointGrant(models.Model):
    item = models.ForeignKey(SharePointItem, related_name="grants", on_delete=models.CASCADE)
    object_id = models.UUIDField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["item", "object_id"], name="one_sharepoint_reader")]


class SearchPassage(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE)
    revision = models.PositiveIntegerField()
    chunk_id = models.CharField(max_length=255)
    body = models.TextField()
    identifiers = models.JSONField(default=list)
    metadata = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["document", "revision", "chunk_id"], name="unique_search_passage")
        ]
        indexes = [models.Index(fields=["document", "revision"], name="search_doc_revision_idx")]
