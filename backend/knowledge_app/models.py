"""
PrivAI B2B SaaS Platform - Knowledge App

Handles:
- Product catalog (Product, Release, SubscriptionPlan, DeploymentType)
- Customer accounts and environments
- Knowledge documents with approval workflow
- Release eligibility and classification
"""

import uuid
from django.db import models
from django.utils import timezone

from core_app.models import Organization, User


class Product(models.Model):
    """Product in the catalog (owned by organization)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='products'
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=60)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'products'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'slug'],
                name='unique_product_slug_per_org'
            )
        ]
    
    def __str__(self):
        return self.name


class Release(models.Model):
    """Product release with explicit ordering (never lexicographic comparison)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='releases'
    )
    version = models.CharField(max_length=50)
    release_order = models.PositiveIntegerField()
    release_date = models.DateField(null=True, blank=True)
    end_of_support_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'releases'
        ordering = ['product', 'release_order']
        constraints = [
            models.UniqueConstraint(
                fields=['product', 'version'],
                name='unique_release_per_product_version'
            ),
            models.UniqueConstraint(
                fields=['product', 'release_order'],
                name='unique_release_order_per_product'
            ),
        ]
    
    def __str__(self):
        return f'{self.product.name} {self.version}'


class SubscriptionPlan(models.Model):
    """Subscription plan (owned by organization)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='subscription_plans'
    )
    name = models.CharField(max_length=60)
    slug = models.SlugField(max_length=60)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'subscription_plans'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'slug'],
                name='unique_subscription_plan_slug_per_org'
            )
        ]
    
    def __str__(self):
        return self.name


class DeploymentType(models.Model):
    """Deployment type (owned by organization)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='deployment_types'
    )
    name = models.CharField(max_length=60)
    slug = models.SlugField(max_length=60)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'deployment_types'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'slug'],
                name='unique_deployment_type_slug_per_org'
            )
        ]
    
    def __str__(self):
        return self.name


class CustomerAccount(models.Model):
    """Customer account (owned by organization)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='customer_accounts'
    )
    name = models.CharField(max_length=120)
    external_id = models.CharField(max_length=100, null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'customer_accounts'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'external_id'],
                condition=models.Q(external_id__isnull=False),
                name='unique_external_id_per_org'
            )
        ]
    
    def __str__(self):
        return self.name


class CustomerEnvironment(models.Model):
    """Customer environment with product context (for support cases)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer_account = models.ForeignKey(
        CustomerAccount,
        on_delete=models.CASCADE,
        related_name='environments'
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name='customer_environments'
    )
    release = models.ForeignKey(
        Release,
        on_delete=models.PROTECT,
        related_name='customer_environments'
    )
    subscription_plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_environments'
    )
    deployment_type = models.ForeignKey(
        DeploymentType,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='customer_environments'
    )
    name = models.CharField(max_length=60)
    is_primary = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'customer_environments'
        ordering = ['customer_account', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['customer_account', 'name'],
                name='unique_environment_per_customer'
            )
        ]
    
    def __str__(self):
        return f'{self.customer_account.name} - {self.name}'


class KnowledgeDocument(models.Model):
    """Knowledge document with approval workflow and release eligibility."""
    
    CLASSIFICATION_INTERNAL = 'internal_only'
    CLASSIFICATION_CUSTOMER = 'customer_visible'
    
    CLASSIFICATION_CHOICES = [
        (CLASSIFICATION_INTERNAL, 'Internal Only'),
        (CLASSIFICATION_CUSTOMER, 'Customer Visible'),
    ]
    
    APPROVAL_DRAFT = 'draft'
    APPROVAL_PENDING_REVIEW = 'pending_review'
    APPROVAL_APPROVED = 'approved'
    APPROVAL_REJECTED = 'rejected'
    APPROVAL_ARCHIVED = 'archived'
    
    APPROVAL_STATUS_CHOICES = [
        (APPROVAL_DRAFT, 'Draft'),
        (APPROVAL_PENDING_REVIEW, 'Pending Review'),
        (APPROVAL_APPROVED, 'Approved'),
        (APPROVAL_REJECTED, 'Rejected'),
        (APPROVAL_ARCHIVED, 'Archived'),
    ]
    
    FILE_TYPE_PDF = 'pdf'
    FILE_TYPE_DOCX = 'docx'
    FILE_TYPE_TXT = 'txt'
    FILE_TYPE_MARKDOWN = 'markdown'
    FILE_TYPE_ARTICLE = 'article'
    
    FILE_TYPE_CHOICES = [
        (FILE_TYPE_PDF, 'PDF'),
        (FILE_TYPE_DOCX, 'Word Document'),
        (FILE_TYPE_TXT, 'Text File'),
        (FILE_TYPE_MARKDOWN, 'Markdown'),
        (FILE_TYPE_ARTICLE, 'Manually Created Article'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='knowledge_documents'
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='owned_documents'
    )
    title = models.CharField(max_length=255)
    file = models.CharField(max_length=255, null=True, blank=True)  # File path
    file_type = models.CharField(max_length=20, choices=FILE_TYPE_CHOICES)
    file_size_bytes = models.BigIntegerField(null=True, blank=True)
    content_hash = models.CharField(max_length=64)
    classification = models.CharField(
        max_length=20,
        choices=CLASSIFICATION_CHOICES,
        default=CLASSIFICATION_INTERNAL
    )
    approval_status = models.CharField(
        max_length=20,
        choices=APPROVAL_STATUS_CHOICES,
        default=APPROVAL_DRAFT
    )
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='approved_documents'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=1)
    active_revision = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    # --- Legacy import provenance -------------------------------------------
    # Stable identifier from the old database, used for retry-safe imports and
    # audit. Unique per organization when present.
    legacy_source_id = models.CharField(max_length=100, null=True, blank=True)
    # Set when the original file could not be found or copied; the record is
    # preserved but cannot be processed until a new original is uploaded.
    requires_reupload = models.BooleanField(default=False)
    # Non-authoritative legacy metadata (old ids, remote URL, ingestion state).
    legacy_metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = 'knowledge_documents'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'approval_status', 'expires_at'],
                name='knowledge_doc_appr_exp_idx'
            ),
            models.Index(
                fields=['organization', 'classification', 'approval_status'],
                name='knowledge_doc_class_status_idx'
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'legacy_source_id'],
                condition=models.Q(legacy_source_id__isnull=False),
                name='unique_legacy_source_per_org'
            ),
        ]
    
    def __str__(self):
        return self.title
    
    def is_eligible(self):
        """Check if document is eligible for use (approved, unexpired, active)."""
        if self.approval_status != self.APPROVAL_APPROVED:
            return False
        if self.expires_at and timezone.now() > self.expires_at:
            return False
        if self.active_revision is None:
            return False
        return True


class KnowledgeDocumentRelease(models.Model):
    """Release eligibility for knowledge documents."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='releases'
    )
    release = models.ForeignKey(
        Release,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='knowledge_documents'
    )
    # For release intervals (applies_from to applies_to)
    applies_from_release = models.ForeignKey(
        Release,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='as_from_release'
    )
    applies_to_release = models.ForeignKey(
        Release,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='as_to_release'
    )
    # Universal flag for documents applicable to all releases
    is_universal = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'knowledge_document_releases'
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'release'],
                condition=models.Q(release__isnull=False),
                name='unique_doc_release_where_specified'
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(release__isnull=False) |
                    models.Q(applies_from_release__isnull=False) |
                    models.Q(is_universal=True)
                ),
                name='doc_release_has_validity'
            ),
        ]
    
    def __str__(self):
        if self.release:
            return f'{self.document.title} for {self.release}'
        if self.is_universal:
            return f'{self.document.title} (universal)'
        return f'{self.document.title} ({self.applies_from_release} to {self.applies_to_release})'


class KnowledgeCustomerRestriction(models.Model):
    """Customer-specific access restrictions for knowledge documents."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='customer_restrictions'
    )
    customer_account = models.ForeignKey(
        CustomerAccount,
        on_delete=models.CASCADE,
        related_name='accessed_documents'
    )
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'knowledge_customer_restrictions'
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'customer_account'],
                name='unique_doc_customer_restriction'
            )
        ]
    
    def __str__(self):
        return f'{self.document.title} restricted to {self.customer_account.name}'


class DocumentRevision(models.Model):
    """Immutable revision of a knowledge document."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='revisions'
    )
    revision = models.PositiveIntegerField()
    file = models.CharField(max_length=255)  # File path
    file_size_bytes = models.BigIntegerField()
    content_hash = models.CharField(max_length=64)
    extracted_text = models.TextField(null=True, blank=True)
    word_count = models.PositiveIntegerField(null=True, blank=True)
    embedding_model = models.CharField(max_length=60, default='text-embedding-3-small')
    embedding_dimensions = models.PositiveIntegerField(default=1536)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'document_revisions'
        constraints = [
            models.UniqueConstraint(
                fields=['document', 'revision'],
                name='unique_document_revision'
            )
        ]
    
    def __str__(self):
        return f'{self.document.title} revision {self.revision}'


class DocumentChunk(models.Model):
    """Single chunk with embedding for retrieval."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='chunks'
    )
    chunk_index = models.PositiveIntegerField()
    chunk_id = models.CharField(max_length=100)  # Deterministic ID for citations
    text = models.TextField()
    # pgvector embedding (1536 dimensions for text-embedding-3-small)
    # This requires pgvector extension in PostgreSQL
    # embedding = models.VectorField(size=1536)
    page_number = models.PositiveIntegerField(null=True, blank=True)
    section_title = models.CharField(max_length=255, null=True, blank=True)
    start_offset = models.PositiveIntegerField(null=True, blank=True)
    end_offset = models.PositiveIntegerField(null=True, blank=True)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'document_chunks'
        constraints = [
            models.UniqueConstraint(
                fields=['revision', 'chunk_index'],
                name='unique_revision_chunk'
            )
        ]
    
    def __str__(self):
        return f'Chunk {self.chunk_index} of {self.revision.document.title}'
