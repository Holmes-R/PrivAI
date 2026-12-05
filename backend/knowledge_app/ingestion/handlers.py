"""Job handlers for ingestion and cleanup."""

from __future__ import annotations

from jobs_app.models import Job

from ..models import DocumentChunk, DocumentRevision, KnowledgeDocument
from . import pipeline
from .storage import delete_original


def _payload(job):
    return job.payload or {}


def handle_ingest(job, worker):
    payload = _payload(job)
    document_id = payload.get('document_id')
    revision_id = payload.get('revision_id')
    document = (
        KnowledgeDocument.objects.select_related('organization')
        .filter(pk=document_id, organization_id=job.organization_id)
        .first()
    )
    if document is None:
        return {'status': 'skipped', 'reason': 'deleted'}
    revision = DocumentRevision.objects.filter(
        pk=revision_id, document=document
    ).first()
    if revision is None:
        return {'status': 'skipped', 'reason': 'revision_deleted'}
    if document.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED:
        return {'status': 'skipped', 'reason': 'archived'}
    try:
        return pipeline.process_revision(document, revision, worker=worker)
    except Exception as error:
        pipeline.mark_failed(document, revision, error)
        raise


def handle_rebuild_embeddings(job, worker):
    payload = _payload(job)
    document = (
        KnowledgeDocument.objects.select_related('organization')
        .filter(pk=payload.get('document_id'), organization_id=job.organization_id)
        .first()
    )
    if document is None:
        return {'status': 'skipped', 'reason': 'deleted'}
    revision = (
        DocumentRevision.objects.filter(
            pk=payload.get('revision_id'), document=document
        ).first()
        or document.revisions.order_by('-revision').first()
    )
    if revision is None:
        return {'status': 'skipped', 'reason': 'no_revision'}
    try:
        return pipeline.process_revision(
            document, revision, worker=worker, force=True
        )
    except Exception as error:
        pipeline.mark_failed(document, revision, error)
        raise


def handle_cleanup_file(job, worker):
    payload = _payload(job)
    files = payload.get('files') or []
    if not files and payload.get('file'):
        files = [payload['file']]
    for name in files:
        delete_original(name)
    return {'status': 'cleaned', 'files': len(files)}


def handle_cleanup_index(job, worker):
    payload = _payload(job)
    revision_ids = payload.get('revision_ids') or []
    deleted = 0
    if revision_ids:
        deleted, _ = DocumentChunk.objects.filter(
            revision_id__in=revision_ids
        ).delete()
    return {'status': 'cleaned', 'objects': deleted}


def handle(job, worker):
    handlers = {
        Job.TYPE_INGEST_DOCUMENT: handle_ingest,
        Job.TYPE_EXTRACT_TEXT: handle_ingest,
        Job.TYPE_GENERATE_EMBEDDINGS: handle_ingest,
        Job.TYPE_REBUILD_EMBEDDINGS: handle_rebuild_embeddings,
        Job.TYPE_CLEANUP_FILE: handle_cleanup_file,
        Job.TYPE_CLEANUP_INDEX: handle_cleanup_index,
    }
    handler = handlers.get(job.job_type)
    if handler is None:
        raise ValueError(f'No handler registered for job type {job.job_type}.')
    return handler(job, worker)
