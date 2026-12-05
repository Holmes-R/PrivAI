"""Domain services for the product catalog and knowledge metadata API."""

from __future__ import annotations

import hashlib

from django.db import transaction
from django.utils import timezone

from core_app.errors import CONFLICT, VALIDATION_ERROR, ApiError

from .models import DocumentRevision, KnowledgeDocument


def create_document_revision(document, content):
    """Append an immutable manual-article revision.

    The current published revision is never replaced. A draft gets the new
    revision as its candidate active revision; an approved document keeps
    serving its old active revision until the new one is approved.
    """
    content = content or ''
    if not content.strip():
        raise ApiError(
            VALIDATION_ERROR, 'Document content cannot be empty.', 400
        )
    encoded = content.encode('utf-8')
    content_hash = hashlib.sha256(encoded).hexdigest()
    latest = document.revisions.order_by('-revision').values_list(
        'revision', flat=True
    ).first()
    next_revision = (latest or 0) + 1
    with transaction.atomic():
        DocumentRevision.objects.create(
            document=document,
            revision=next_revision,
            file='',
            file_size_bytes=len(encoded),
            content_hash=content_hash,
            extracted_text=content,
            word_count=len(content.split()),
            # Embeddings are produced by the ingestion pipeline; do not claim
            # a model or dimensions for a manually entered revision.
            embedding_model='',
            embedding_dimensions=0,
        )
        document.revision = next_revision
        document.content_hash = content_hash
        document.requires_reupload = False
        if document.approval_status in (
            KnowledgeDocument.APPROVAL_DRAFT,
            KnowledgeDocument.APPROVAL_PENDING_REVIEW,
        ):
            document.active_revision = next_revision
        document.save(
            update_fields=[
                'revision',
                'content_hash',
                'requires_reupload',
                'active_revision',
                'updated_at',
            ]
        )
    return next_revision


def submit_for_review(document):
    if document.approval_status not in (
        KnowledgeDocument.APPROVAL_DRAFT,
        KnowledgeDocument.APPROVAL_REJECTED,
    ):
        raise ApiError(
            CONFLICT,
            'Only draft or rejected documents can be submitted for review.',
            409,
        )
    document.approval_status = KnowledgeDocument.APPROVAL_PENDING_REVIEW
    document.save(update_fields=['approval_status', 'updated_at'])
    return document


def approve_document(document, actor):
    if document.expires_at and document.expires_at <= timezone.now():
        raise ApiError(
            CONFLICT, 'Expired documents cannot be approved.', 409
        )
    revision = document.revisions.filter(
        revision=document.revision
    ).first()
    if revision is None or not (revision.extracted_text or '').strip():
        raise ApiError(
            CONFLICT,
            'The current revision has no processed text to approve.',
            409,
        )
    document.approval_status = KnowledgeDocument.APPROVAL_APPROVED
    document.approved_by = actor
    document.approved_at = timezone.now()
    document.active_revision = document.revision
    document.save(
        update_fields=[
            'approval_status',
            'approved_by',
            'approved_at',
            'active_revision',
            'updated_at',
        ]
    )
    return document


def reject_document(document):
    if document.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED:
        raise ApiError(
            CONFLICT, 'Archived documents cannot be rejected.', 409
        )
    document.approval_status = KnowledgeDocument.APPROVAL_REJECTED
    document.approved_by = None
    document.approved_at = None
    document.active_revision = None
    document.save(
        update_fields=[
            'approval_status',
            'approved_by',
            'approved_at',
            'active_revision',
            'updated_at',
        ]
    )
    return document


def archive_document(document):
    document.approval_status = KnowledgeDocument.APPROVAL_ARCHIVED
    document.active_revision = None
    document.save(
        update_fields=['approval_status', 'active_revision', 'updated_at']
    )
    return document


def set_primary_environment(customer_account, environment):
    """Keep at most one primary environment per customer account."""
    if not environment.is_primary:
        return environment
    with transaction.atomic():
        customer_account.environments.exclude(pk=environment.pk).filter(
            is_primary=True
        ).update(is_primary=False)
        environment.save(update_fields=['is_primary', 'updated_at'])
    return environment
