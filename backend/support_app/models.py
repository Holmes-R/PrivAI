"""
PrivAI B2B SaaS Platform - Support App

Handles:
- Support cases
- Drafts with streaming and citations
- Saved answers and macros
- Change impact reviews
- Knowledge gaps and feedback
"""

import uuid
from django.db import models
from django.utils import timezone

from core_app.models import Organization, User
from knowledge_app.models import KnowledgeDocument, DocumentRevision, DocumentChunk, CustomerEnvironment


class SupportCase(models.Model):
    """Support case with customer context."""
    
    STATUS_OPEN = 'open'
    STATUS_WAITING = 'waiting_on_customer'
    STATUS_RESOLVED = 'resolved'
    STATUS_CLOSED = 'closed'
    
    STATUS_CHOICES = [
        (STATUS_OPEN, 'Open'),
        (STATUS_WAITING, 'Waiting on Customer'),
        (STATUS_RESOLVED, 'Resolved'),
        (STATUS_CLOSED, 'Closed'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='support_cases'
    )
    agent = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='support_cases'
    )
    customer_account = models.ForeignKey(
        'knowledge_app.CustomerAccount',
        on_delete=models.CASCADE,
        related_name='support_cases'
    )
    customer_environment = models.ForeignKey(
        CustomerEnvironment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_cases'
    )
    title = models.CharField(max_length=255)
    external_ticket_id = models.CharField(max_length=100, null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_OPEN
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'support_cases'
        ordering = ['-updated_at']
        indexes = [
            models.Index(
                fields=['organization', 'status', 'updated_at'],
                name='support_case_status_upd_idx'
            ),
            models.Index(
                fields=['agent', 'status'],
                name='support_case_agent_status_idx'
            ),
        ]
    
    def __str__(self):
        return self.title


class CaseMessage(models.Model):
    """Message in a support case (agent or customer)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(
        SupportCase,
        on_delete=models.CASCADE,
        related_name='messages'
    )
    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='case_messages'
    )
    content = models.TextField()
    is_customer_visible = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'case_messages'
        ordering = ['created_at']
        indexes = [
            models.Index(
                fields=['case', 'created_at'],
                name='case_message_case_created_idx'
            ),
        ]
    
    def __str__(self):
        return f'Message in {self.case.title}'


class Draft(models.Model):
    """Generated draft response (customer reply or internal notes)."""
    
    TYPE_CUSTOMER_REPLY = 'customer_reply'
    TYPE_INTERNAL_NOTES = 'internal_notes'
    
    TYPE_CHOICES = [
        (TYPE_CUSTOMER_REPLY, 'Customer Reply'),
        (TYPE_INTERNAL_NOTES, 'Internal Notes'),
    ]
    
    STATUS_GENERATING = 'generating'
    STATUS_PARTIAL = 'partial'
    STATUS_COMPLETE = 'complete'
    STATUS_FAILED = 'failed'
    STATUS_CANCELED = 'canceled'
    
    STATUS_CHOICES = [
        (STATUS_GENERATING, 'Generating'),
        (STATUS_PARTIAL, 'Partial'),
        (STATUS_COMPLETE, 'Complete'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_CANCELED, 'Canceled'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(
        SupportCase,
        on_delete=models.CASCADE,
        related_name='drafts'
    )
    version = models.PositiveIntegerField()
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    draft_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    content = models.TextField(blank=True, default='')
    is_edited = models.BooleanField(default=False)

    # Typed generation result. ``evidence_snapshot`` keeps the exact passage
    # text and source identity used, so later source changes can be detected
    # without trusting the current revision.
    clarifying_questions = models.JSONField(default=list, blank=True)
    escalation_needed = models.BooleanField(default=False)
    escalation_reason = models.TextField(blank=True, default='')
    evidence_snapshot = models.JSONField(default=list, blank=True)
    generation_config = models.JSONField(default=dict, blank=True)
    provider_outcome = models.CharField(max_length=30, blank=True, default='')
    error_code = models.CharField(max_length=60, blank=True, default='')

    # Generation metadata
    generation_model = models.CharField(max_length=60, null=True, blank=True)
    generation_tokens_input = models.PositiveIntegerField(null=True, blank=True)
    generation_tokens_output = models.PositiveIntegerField(null=True, blank=True)
    generation_cost_usd = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        null=True,
        blank=True
    )
    retrieval_latency_ms = models.PositiveIntegerField(null=True, blank=True)
    generation_latency_ms = models.PositiveIntegerField(null=True, blank=True)
    
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_GENERATING
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='created_drafts'
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'drafts'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['case', 'version'],
                name='unique_case_draft_version'
            )
        ]
        indexes = [
            models.Index(
                fields=['case', 'created_at'],
                name='draft_case_created_idx'
            ),
        ]
    
    def __str__(self):
        return f'Draft v{self.version} of {self.case.title}'


class DraftCitation(models.Model):
    """Citation in a draft (reference to source passage)."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(
        Draft,
        on_delete=models.CASCADE,
        related_name='citations'
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='draft_citations'
    )
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='draft_citations'
    )
    chunk = models.ForeignKey(
        DocumentChunk,
        on_delete=models.CASCADE,
        related_name='draft_citations'
    )
    citation_number = models.PositiveIntegerField()
    relevance_score = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'draft_citations'
        constraints = [
            models.UniqueConstraint(
                fields=['draft', 'citation_number'],
                name='unique_draft_citation_number'
            )
        ]
    
    def __str__(self):
        return f'Citation {self.citation_number} in {self.draft}'


class DraftClaim(models.Model):
    """Claim or recommendation in a draft with supporting citations."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(
        Draft,
        on_delete=models.CASCADE,
        related_name='claims'
    )
    claim_text = models.TextField()
    citation_numbers = models.JSONField(default=list)  # [1, 2, 3]
    # Independent, deterministic support check. This measures lexical overlap
    # with the cited passages; it is not factual entailment and never
    # auto-approves a draft.
    supported = models.BooleanField(null=True, blank=True)
    support_score = models.FloatField(null=True, blank=True)
    invalid_citation_numbers = models.JSONField(default=list, blank=True)
    start_offset = models.PositiveIntegerField(default=0)
    end_offset = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'draft_claims'
    
    def __str__(self):
        return f'Claim in {self.draft}'


class SavedAnswer(models.Model):
    """Template answer saved by agent for reuse."""
    
    REVIEW_CURRENT = 'current'
    REVIEW_NEEDS_REVIEW = 'needs_review'
    REVIEW_OUTDATED = 'outdated'
    
    REVIEW_STATUS_CHOICES = [
        (REVIEW_CURRENT, 'Current'),
        (REVIEW_NEEDS_REVIEW, 'Needs Review'),
        (REVIEW_OUTDATED, 'Outdated'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='saved_answers'
    )
    title = models.CharField(max_length=255)
    question_pattern = models.TextField()
    answer_template = models.TextField()
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_saved_answers'
    )
    last_reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_saved_answers'
    )
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(
        max_length=20,
        choices=REVIEW_STATUS_CHOICES,
        default=REVIEW_CURRENT
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'saved_answers'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'review_status'],
                name='saved_answer_org_review_idx'
            ),
        ]
    
    def __str__(self):
        return self.title


class SavedAnswerDependency(models.Model):
    """Dependency between saved answer and source passage."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    saved_answer = models.ForeignKey(
        SavedAnswer,
        on_delete=models.CASCADE,
        related_name='dependencies'
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='saved_answer_dependencies'
    )
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='saved_answer_dependencies'
    )
    chunk = models.ForeignKey(
        DocumentChunk,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='saved_answer_dependencies'
    )
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'saved_answer_dependencies'
        constraints = [
            models.UniqueConstraint(
                fields=['saved_answer', 'chunk'],
                condition=models.Q(chunk__isnull=False),
                name='unique_saved_answer_chunk_dependency'
            )
        ]
    
    def __str__(self):
        return f'{self.saved_answer.title} depends on {self.document.title}'


class Macro(models.Model):
    """Text macro for quick insertion into drafts."""
    
    REVIEW_CURRENT = 'current'
    REVIEW_NEEDS_REVIEW = 'needs_review'
    REVIEW_OUTDATED = 'outdated'
    
    REVIEW_STATUS_CHOICES = [
        (REVIEW_CURRENT, 'Current'),
        (REVIEW_NEEDS_REVIEW, 'Needs Review'),
        (REVIEW_OUTDATED, 'Outdated'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='macros'
    )
    shortcode = models.CharField(max_length=60)
    title = models.CharField(max_length=255)
    content = models.TextField()
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_macros'
    )
    last_reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_macros'
    )
    last_reviewed_at = models.DateTimeField(null=True, blank=True)
    review_status = models.CharField(
        max_length=20,
        choices=REVIEW_STATUS_CHOICES,
        default=REVIEW_CURRENT
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'macros'
        ordering = ['shortcode']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'shortcode'],
                name='unique_macro_shortcode_per_org'
            )
        ]
    
    def __str__(self):
        return f'{self.shortcode} - {self.title}'


class MacroDependency(models.Model):
    """Dependency between macro and source passage."""
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    macro = models.ForeignKey(
        Macro,
        on_delete=models.CASCADE,
        related_name='dependencies'
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='macro_dependencies'
    )
    revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='macro_dependencies'
    )
    chunk = models.ForeignKey(
        DocumentChunk,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='macro_dependencies'
    )
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'macro_dependencies'
        constraints = [
            models.UniqueConstraint(
                fields=['macro', 'chunk'],
                condition=models.Q(chunk__isnull=False),
                name='unique_macro_chunk_dependency'
            )
        ]
    
    def __str__(self):
        return f'{self.macro.shortcode} depends on {self.document.title}'


class ChangeImpactReview(models.Model):
    """Review required when knowledge source changes."""
    
    STATUS_PENDING = 'pending'
    STATUS_IN_REVIEW = 'in_review'
    STATUS_COMPLETED = 'completed'
    STATUS_DISMISSED = 'dismissed'
    
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_IN_REVIEW, 'In Review'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_DISMISSED, 'Dismissed'),
    ]
    
    DECISION_REVALIDATED = 'revalidated'
    DECISION_REGENERATED = 'regenerated'
    DECISION_REPLACED = 'replaced'
    DECISION_RETIRED = 'retired'
    
    DECISION_CHOICES = [
        (DECISION_REVALIDATED, 'Revalidated'),
        (DECISION_REGENERATED, 'Regenerated'),
        (DECISION_REPLACED, 'Replaced'),
        (DECISION_RETIRED, 'Retired'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='change_impact_reviews'
    )
    document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.CASCADE,
        related_name='change_reviews'
    )
    old_revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='old_impact_reviews'
    )
    new_revision = models.ForeignKey(
        DocumentRevision,
        on_delete=models.CASCADE,
        related_name='new_impact_reviews'
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )
    assigned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_impact_reviews'
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='completed_impact_reviews'
    )
    decision = models.CharField(
        max_length=20,
        choices=DECISION_CHOICES,
        null=True,
        blank=True
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    completed_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'change_impact_reviews'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'status', 'created_at'],
                name='change_review_org_stat_cr_idx'
            ),
            models.Index(
                fields=['assigned_to', 'status'],
                name='change_review_asg_status_idx'
            ),
        ]
    
    def __str__(self):
        return f'Impact review for {self.document.title}'


class ChangeImpactItem(models.Model):
    """Individual item affected by a source change."""
    
    CONTENT_SAVED_ANSWER = 'saved_answer'
    CONTENT_MACRO = 'macro'
    CONTENT_DRAFT = 'draft'
    
    CONTENT_TYPE_CHOICES = [
        (CONTENT_SAVED_ANSWER, 'Saved Answer'),
        (CONTENT_MACRO, 'Macro'),
        (CONTENT_DRAFT, 'Draft'),
    ]
    
    STATUS_PENDING = 'pending'
    STATUS_REVIEWED = 'reviewed'
    STATUS_REGENERATED = 'regenerated'
    STATUS_KEPT = 'kept'
    STATUS_RETIRED = 'retired'
    
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_REVIEWED, 'Reviewed'),
        (STATUS_REGENERATED, 'Regenerated'),
        (STATUS_KEPT, 'Kept'),
        (STATUS_RETIRED, 'Retired'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(
        ChangeImpactReview,
        on_delete=models.CASCADE,
        related_name='items'
    )
    content_type = models.CharField(max_length=20, choices=CONTENT_TYPE_CHOICES)
    object_id = models.UUIDField()
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        db_table = 'change_impact_items'
    
    def __str__(self):
        return f'{self.get_content_type_display()} in {self.review}'


class KnowledgeGap(models.Model):
    """Known gap in knowledge requiring documentation."""
    
    STATUS_IDENTIFIED = 'identified'
    STATUS_ASSIGNED = 'assigned'
    STATUS_IN_PROGRESS = 'in_progress'
    STATUS_RESOLVED = 'resolved'
    STATUS_WONT_FIX = 'wont_fix'
    
    STATUS_CHOICES = [
        (STATUS_IDENTIFIED, 'Identified'),
        (STATUS_ASSIGNED, 'Assigned'),
        (STATUS_IN_PROGRESS, 'In Progress'),
        (STATUS_RESOLVED, 'Resolved'),
        (STATUS_WONT_FIX, 'Won\'t Fix'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='knowledge_gaps'
    )
    title = models.CharField(max_length=255)
    description = models.TextField()
    question_patterns = models.JSONField(default=list)
    affected_product = models.ForeignKey(
        'knowledge_app.Product',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='knowledge_gaps'
    )
    affected_releases = models.JSONField(default=list)  # List of Release UUIDs
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_IDENTIFIED
    )
    assigned_to = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_gaps'
    )
    resolved_by_document = models.ForeignKey(
        KnowledgeDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='resolved_gaps'
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='created_gaps'
    )
    created_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        db_table = 'knowledge_gaps'
        ordering = ['-created_at']
        indexes = [
            models.Index(
                fields=['organization', 'status'],
                name='knowledge_gap_org_status_idx'
            ),
        ]
    
    def __str__(self):
        return self.title


class AgentFeedback(models.Model):
    """Feedback from agent about draft quality."""
    
    FEEDBACK_WRONG_VERSION = 'wrong_version'
    FEEDBACK_MISSING_EVIDENCE = 'missing_evidence'
    FEEDBACK_INCORRECT_ANSWER = 'incorrect_answer'
    FEEDBACK_OUTDATED_SOURCE = 'outdated_source'
    FEEDBACK_TONE = 'tone_preference'
    
    FEEDBACK_TYPE_CHOICES = [
        (FEEDBACK_WRONG_VERSION, 'Wrong Product Version'),
        (FEEDBACK_MISSING_EVIDENCE, 'Missing Evidence'),
        (FEEDBACK_INCORRECT_ANSWER, 'Incorrect Answer'),
        (FEEDBACK_OUTDATED_SOURCE, 'Outdated Source'),
        (FEEDBACK_TONE, 'Tone Preference'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    draft = models.ForeignKey(
        Draft,
        on_delete=models.CASCADE,
        related_name='feedback'
    )
    agent = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='feedback_given'
    )
    feedback_type = models.CharField(max_length=30, choices=FEEDBACK_TYPE_CHOICES)
    comment = models.TextField()
    knowledge_gap = models.ForeignKey(
        KnowledgeGap,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='feedback_entries'
    )
    created_at = models.DateTimeField(default=timezone.now)
    
    class Meta:
        db_table = 'agent_feedback'
        ordering = ['-created_at']
    
    def __str__(self):
        return f'{self.get_feedback_type_display()} on {self.draft}'
