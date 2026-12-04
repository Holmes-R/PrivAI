"""Migration bookkeeping for importing the legacy PrivAI database.

These models are operational: they record old-to-new identifier mappings,
migration runs, and historical legacy content that cannot be safely projected
into the new support models (conversations and quality reports). Archived
content is never used for retrieval or generation.
"""

import uuid

from django.db import models
from django.utils import timezone

from core_app.models import Organization, User
from knowledge_app.models import KnowledgeDocument


class MigrationRun(models.Model):
    """One execution of ``migrate_legacy`` in apply mode."""

    MODE_DRY_RUN = 'dry_run'
    MODE_APPLY = 'apply'
    MODE_CHOICES = [
        (MODE_DRY_RUN, 'Dry Run'),
        (MODE_APPLY, 'Apply'),
    ]

    STATUS_RUNNING = 'running'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_RUNNING, 'Running'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_FAILED, 'Failed'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default=STATUS_RUNNING
    )
    source_alias = models.CharField(max_length=60)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(default=dict, blank=True)
    report = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        db_table = 'migration_runs'
        ordering = ['-started_at']

    def __str__(self):
        return f'{self.mode} migration ({self.status})'


class LegacyRecordMap(models.Model):
    """Explicit old-to-new identifier mapping.

    ``new_id`` is a UUID because every target model uses a UUID primary key.
    The mapping is the source of truth for retry-safe imports: a re-run that
    finds a mapping skips the record instead of creating a duplicate.
    """

    id = models.BigAutoField(primary_key=True)
    source_alias = models.CharField(max_length=60, default='default')
    entity_type = models.CharField(max_length=40)
    legacy_id = models.CharField(max_length=100)
    new_id = models.UUIDField(null=True, blank=True)
    checksum = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'legacy_record_map'
        ordering = ['entity_type', 'legacy_id']
        constraints = [
            models.UniqueConstraint(
                fields=['source_alias', 'entity_type', 'legacy_id'],
                name='unique_legacy_mapping_per_source',
            ),
        ]
        indexes = [
            models.Index(
                fields=['entity_type', 'new_id'],
                name='legacy_map_entity_new_idx',
            ),
        ]

    def __str__(self):
        return f'{self.entity_type}:{self.legacy_id} -> {self.new_id}'


class LegacyConversation(models.Model):
    """Historical question/answer text preserved from the legacy app.

    Legacy citations were produced against the old index and are **not**
    verified against the new one. ``citation_status`` stays ``unverified`` and
    the record is never used as evidence. Records whose tenant cannot be
    determined are stored with ``needs_review=True`` and no organization.
    """

    SOURCE_CHAT_HISTORY = 'chat_history'
    SOURCE_GLOBAL_QUESTION = 'global_question'
    SOURCE_CHOICES = [
        (SOURCE_CHAT_HISTORY, 'Document Chat'),
        (SOURCE_GLOBAL_QUESTION, 'Global Question'),
    ]

    CITATION_UNVERIFIED = 'unverified'
    CITATION_STATUS_CHOICES = [
        (CITATION_UNVERIFIED, 'Unverified (legacy)'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_alias = models.CharField(max_length=60, default='default')
    legacy_source_id = models.CharField(max_length=100)
    source_kind = models.CharField(max_length=20, choices=SOURCE_CHOICES)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_conversations',
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_conversations',
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_conversations',
    )
    question = models.TextField()
    answer = models.TextField(blank=True)
    legacy_sources = models.JSONField(default=list, blank=True)
    citation_status = models.CharField(
        max_length=20,
        choices=CITATION_STATUS_CHOICES,
        default=CITATION_UNVERIFIED,
    )
    needs_review = models.BooleanField(default=False)
    legacy_created_at = models.DateTimeField(null=True, blank=True)
    imported_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'legacy_conversations'
        ordering = ['-legacy_created_at', '-imported_at']
        constraints = [
            models.UniqueConstraint(
                fields=['source_alias', 'source_kind', 'legacy_source_id'],
                name='unique_legacy_conversation_per_source',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'legacy_created_at'],
                name='legacy_conv_org_created_idx',
            ),
        ]

    def __str__(self):
        return f'Legacy conversation {self.legacy_source_id}'


class LegacyQualityReport(models.Model):
    """Historical quality report preserved from the legacy app.

    Reports are archived rather than converted into new feedback categories,
    because the legacy reason text and target revision cannot be verified
    against the new index. They are never used for retrieval.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_alias = models.CharField(max_length=60, default='default')
    legacy_source_id = models.CharField(max_length=100)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_quality_reports',
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_quality_reports',
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='legacy_quality_reports',
    )
    reason = models.TextField(blank=True)
    legacy_revision = models.PositiveIntegerField(null=True, blank=True)
    legacy_chunk_id = models.CharField(max_length=255, blank=True)
    resolved = models.BooleanField(default=False)
    needs_review = models.BooleanField(default=False)
    legacy_created_at = models.DateTimeField(null=True, blank=True)
    imported_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'legacy_quality_reports'
        ordering = ['-legacy_created_at', '-imported_at']
        constraints = [
            models.UniqueConstraint(
                fields=['source_alias', 'legacy_source_id'],
                name='unique_legacy_report_per_source',
            ),
        ]
        indexes = [
            models.Index(
                fields=['organization', 'resolved'],
                name='legacy_report_org_resolved_idx',
            ),
        ]

    def __str__(self):
        return f'Legacy quality report {self.legacy_source_id}'
