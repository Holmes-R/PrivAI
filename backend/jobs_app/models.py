"""
PrivAI B2B SaaS Platform - Jobs App

Handles:
- Durable job queue backed by PostgreSQL
- Worker leases and heartbeats
- Job retry and recovery
- Audit logging and operational metrics
"""

import uuid
from django.db import models
from django.utils import timezone

from core_app.models import Organization, User


class Job(models.Model):
    """Durable job with SKIP LOCKED for concurrent workers."""
    
    # Job types
    TYPE_INGEST_DOCUMENT = 'ingest_document'
    TYPE_EXTRACT_TEXT = 'extract_text'
    TYPE_GENERATE_EMBEDDINGS = 'generate_embeddings'
    TYPE_CLEANUP_FILE = 'cleanup_file'
    TYPE_CLEANUP_INDEX = 'cleanup_index'
    TYPE_REBUILD_EMBEDDINGS = 'rebuild_embeddings'
    
    TYPE_CHOICES = [
        (TYPE_INGEST_DOCUMENT, 'Ingest Document'),
        (TYPE_EXTRACT_TEXT, 'Extract Text'),
        (TYPE_GENERATE_EMBEDDINGS, 'Generate Embeddings'),
        (TYPE_CLEANUP_FILE, 'Cleanup File'),
        (TYPE_CLEANUP_INDEX, 'Cleanup Index'),
        (TYPE_REBUILD_EMBEDDINGS, 'Rebuild Embeddings'),
    ]

    # Worker queue partitions. A worker claims only these types so ingestion,
    # cleanup and maintenance can run in separate processes.
    INGESTION_TYPES = (TYPE_INGEST_DOCUMENT, TYPE_EXTRACT_TEXT)
    EMBEDDING_TYPES = (TYPE_GENERATE_EMBEDDINGS, TYPE_REBUILD_EMBEDDINGS)
    CLEANUP_TYPES = (TYPE_CLEANUP_FILE, TYPE_CLEANUP_INDEX)
    MAINTENANCE_TYPES = EMBEDDING_TYPES + CLEANUP_TYPES
    
    # Job status
    STATUS_QUEUED = 'queued'
    STATUS_CLAIMED = 'claimed'
    STATUS_RUNNING = 'running'
    STATUS_SUCCEEDED = 'succeeded'
    STATUS_FAILED = 'failed'
    STATUS_CANCELED = 'canceled'
    
    STATUS_CHOICES = [
        (STATUS_QUEUED, 'Queued'),
        (STATUS_CLAIMED, 'Claimed'),
        (STATUS_RUNNING, 'Running'),
        (STATUS_SUCCEEDED, 'Succeeded'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_CANCELED, 'Canceled'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='jobs'
    )
    job_type = models.CharField(max_length=60, choices=TYPE_CHOICES)
    payload = models.JSONField(default=dict)
    priority = models.IntegerField(default=0)
    
    # Status and execution
    # A unique key makes retry-sensitive operations idempotent. It is scoped to
    # the organization and job type and only set when the caller opts in.
    dedupe_key = models.CharField(max_length=120, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_QUEUED,
        db_index=True
    )
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    # Backoff target. NULL means immediately claimable.
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    
    # Worker lease
    lease_until = models.DateTimeField(null=True, blank=True, db_index=True)
    claim_token = models.UUIDField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    
    # Progress tracking
    progress_percent = models.PositiveIntegerField(default=0)
    progress_message = models.TextField(blank=True)
    
    # Result and error
    error_message = models.TextField(blank=True)
    result = models.JSONField(null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'jobs'
        ordering = ['priority', 'created_at']
        indexes = [
            models.Index(
                fields=['status', 'priority', 'created_at'],
                name='job_queue_idx'
            ),
            models.Index(
                fields=['organization', 'job_type', 'status'],
                name='job_org_type_status_idx'
            ),
            models.Index(
                fields=['lease_until'],
                condition=models.Q(status__in=['claimed', 'running']),
                name='job_lease_recovery_idx'
            ),
            models.Index(
                fields=['next_attempt_at'],
                name='job_next_attempt_idx'
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'job_type', 'dedupe_key'],
                condition=models.Q(dedupe_key__isnull=False),
                name='unique_job_dedupe_per_org'
            ),
        ]
    
    def __str__(self):
        return f'{self.get_job_type_display()} ({self.status})'


class AuditLog(models.Model):
    """Audit log for security and compliance."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='audit_logs'
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs'
    )
    action = models.CharField(max_length=100)
    resource_type = models.CharField(max_length=60)
    resource_id = models.UUIDField(null=True, blank=True)
    changes = models.JSONField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    
    class Meta:
        db_table = 'audit_logs'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'created_at'],
                name='audit_org_created_idx'
            ),
            models.Index(
                fields=['resource_type', 'resource_id', 'created_at'],
                name='audit_resource_created_idx'
            ),
        ]
    
    def __str__(self):
        return f'{self.action} on {self.resource_type}'


class OperationalMetric(models.Model):
    """Operational metrics for monitoring."""
    
    METRIC_TYPE_COUNTER = 'counter'
    METRIC_TYPE_GAUGE = 'gauge'
    METRIC_TYPE_HISTOGRAM = 'histogram'
    
    METRIC_TYPE_CHOICES = [
        (METRIC_TYPE_COUNTER, 'Counter'),
        (METRIC_TYPE_GAUGE, 'Gauge'),
        (METRIC_TYPE_HISTOGRAM, 'Histogram'),
    ]
    
    id = models.BigAutoField(primary_key=True)
    metric_name = models.CharField(max_length=100, db_index=True)
    metric_type = models.CharField(max_length=20, choices=METRIC_TYPE_CHOICES)
    value = models.FloatField()
    labels = models.JSONField(default=dict)
    recorded_at = models.DateTimeField(default=timezone.now, db_index=True)
    
    class Meta:
        db_table = 'operational_metrics'
        ordering = ['-recorded_at']
        indexes = [
            models.Index(
                fields=['metric_name', 'recorded_at'],
                name='metric_name_recorded_idx'
            ),
        ]
    
    def __str__(self):
        return f'{self.metric_name} = {self.value}'
