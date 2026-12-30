"""Create documents and revisions from validated uploads."""

from __future__ import annotations

import hashlib
import uuid

from django.db import transaction
from django.utils import timezone
from django.utils.text import get_valid_filename

from billing_app import services as billing_services
from jobs_app import queue as job_queue
from jobs_app.models import Job

from ..models import DocumentRevision, KnowledgeDocument
from .storage import delete_original, save_original
from .validation import InvalidUpload, validate_upload


def _hash_upload(upload):
    digest = hashlib.sha256()
    size = 0
    try:
        upload.seek(0)
        for block in iter(lambda: upload.read(1024 * 1024), b''):
            size += len(block)
            digest.update(block)
    finally:
        upload.seek(0)
    return digest.hexdigest(), size


def _title_from_upload(upload, title):
    title = (title or '').strip()
    if title:
        return title
    name = get_valid_filename(upload.name or 'Document')
    stem = name.rsplit('.', 1)[0].replace('_', ' ').replace('-', ' ').strip()
    return (stem or 'Untitled document')[:255]


def find_reusable_document(organization, content_hash, file_type):
    """Find a non-archived document with identical bytes in this tenant.

    Hashes are scoped to the organization: identical content in another tenant
    is never returned.
    """
    return (
        KnowledgeDocument.objects.filter(
            organization=organization,
            content_hash=content_hash,
            file_type=file_type,
        )
        .exclude(approval_status=KnowledgeDocument.APPROVAL_ARCHIVED)
        .order_by('-created_at')
        .first()
    )


def create_uploaded_document(
    organization,
    user,
    upload,
    *,
    title='',
    classification=KnowledgeDocument.CLASSIFICATION_INTERNAL,
    declared_type=None,
    dedupe_key=None,
):
    validated = validate_upload(upload, declared_type=declared_type)
    content_hash, size = _hash_upload(upload)
    document_id = uuid.uuid4()
    reservations = billing_services.reserve_document_reservations(
        organization,
        document_id,
        is_new_document=True,
        storage_bytes=size,
    )
    filename = upload.name or 'original'
    stored_name = None
    try:
        stored_name = save_original(
            upload, organization.id, document_id, 1, filename
        )
        with transaction.atomic():
            document = KnowledgeDocument.objects.create(
                id=document_id,
                organization=organization,
                owner=user,
                title=_title_from_upload(upload, title),
                file_type=validated.file_type,
                file_size_bytes=size,
                content_hash=content_hash,
                classification=classification,
                approval_status=KnowledgeDocument.APPROVAL_DRAFT,
                requires_reupload=False,
                processing_status=KnowledgeDocument.PROCESSING_PENDING,
            )
            revision = DocumentRevision.objects.create(
                document=document,
                revision=1,
                file=stored_name,
                file_size_bytes=size,
                content_hash=content_hash,
                status=DocumentRevision.STATUS_PENDING,
            )
            document.revision = 1
            document.save(update_fields=['revision', 'updated_at'])
            billing_services.settle_quotas(reservations)
            job_queue.enqueue(
                organization,
                Job.TYPE_INGEST_DOCUMENT,
                {
                    'document_id': str(document.id),
                    'revision_id': str(revision.id),
                },
                dedupe_key=dedupe_key or f'ingest:{revision.id}',
            )
    except Exception:
        if stored_name:
            try:
                delete_original(stored_name)
            except Exception:
                pass
        billing_services.release_quotas(reservations)
        raise
    return document, revision


def add_uploaded_revision(document, upload, *, declared_type=None):
    if document.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED:
        raise InvalidUpload(
            'document_archived', 'Archived documents cannot receive revisions.'
        )
    validated = validate_upload(upload, declared_type=declared_type)
    if validated.file_type != document.file_type:
        raise InvalidUpload(
            'file_type_mismatch',
            'A revision must use the same file type as the document.',
        )
    content_hash, size = _hash_upload(upload)
    latest = (
        document.revisions.order_by('-revision')
        .values_list('revision', flat=True)
        .first()
        or 0
    )
    next_revision = latest + 1
    revision_id = uuid.uuid4()
    reservations = billing_services.reserve_document_reservations(
        document.organization,
        document.id,
        is_new_document=False,
        storage_bytes=size,
        storage_reference_type='document_revision',
        storage_reference_id=revision_id,
    )
    stored_name = None
    try:
        stored_name = save_original(
            upload,
            document.organization_id,
            document.id,
            next_revision,
            upload.name,
        )
        with transaction.atomic():
            revision = DocumentRevision.objects.create(
                id=revision_id,
                document=document,
                revision=next_revision,
                file=stored_name,
                file_size_bytes=size,
                content_hash=content_hash,
                status=DocumentRevision.STATUS_PENDING,
            )
            document.revision = next_revision
            document.content_hash = content_hash
            document.file_size_bytes = size
            document.requires_reupload = False
            document.processing_status = KnowledgeDocument.PROCESSING_PENDING
            document.processing_error = ''
            document.save(
                update_fields=[
                    'revision',
                    'content_hash',
                    'file_size_bytes',
                    'requires_reupload',
                    'processing_status',
                    'processing_error',
                    'updated_at',
                ]
            )
            billing_services.settle_quotas(reservations)
            job_queue.enqueue(
                document.organization,
                Job.TYPE_INGEST_DOCUMENT,
                {
                    'document_id': str(document.id),
                    'revision_id': str(revision.id),
                },
                dedupe_key=f'ingest:{revision.id}',
            )
    except Exception:
        if stored_name:
            try:
                delete_original(stored_name)
            except Exception:
                pass
        billing_services.release_quotas(reservations)
        raise
    return document, revision


def reprocess_document(document, revision=None):
    """Requeue processing for the latest (or given) revision."""
    revision = revision or document.revisions.order_by('-revision').first()
    if revision is None:
        if document.requires_reupload or not document.file:
            raise InvalidUpload(
                'original_missing',
                'Upload an original file before processing this document.',
            )
        raise InvalidUpload(
            'no_revision', 'This document has no revision to process.'
        )
    DocumentRevision.objects.filter(pk=revision.pk).update(
        status=DocumentRevision.STATUS_PENDING,
        error_message='',
    )
    KnowledgeDocument.objects.filter(pk=document.pk).update(
        processing_status=KnowledgeDocument.PROCESSING_PENDING,
        processing_error='',
        updated_at=timezone.now(),
    )
    job_queue.enqueue(
        document.organization,
        Job.TYPE_INGEST_DOCUMENT,
        {
            'document_id': str(document.id),
            'revision_id': str(revision.id),
        },
    )
    return revision
