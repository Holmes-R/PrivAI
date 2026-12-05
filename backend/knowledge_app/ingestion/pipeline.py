"""Ingestion pipeline: extract, chunk, embed and publish one revision.

No database transaction is held while reading originals, parsing a document or
calling an embedding provider. The final write is a short atomic transaction
that re-checks the document and revision still exist and have not been
withdrawn, so a stale worker cannot restore deleted or archived content.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import DocumentChunk, DocumentRevision, KnowledgeDocument
from .chunking import chunk_text
from .embeddings import EmbeddingError, embed_texts
from .extract import ExtractionError, extract_file
from .storage import StorageError, hash_original, materialize_original

logger = logging.getLogger(__name__)


class PipelineError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def _error_text(error):
    code = getattr(error, 'code', 'processing_failed')
    message = getattr(error, 'message', 'The document could not be processed.')
    return f'{code}: {message}'[:1000]


def mark_failed(document, revision, error):
    failure = _error_text(error)
    now = timezone.now()
    DocumentRevision.objects.filter(pk=revision.pk).update(
        status=DocumentRevision.STATUS_FAILED,
        error_message=failure,
        processed_at=now,
    )
    KnowledgeDocument.objects.filter(pk=document.pk).update(
        processing_status=KnowledgeDocument.PROCESSING_FAILED,
        processing_error=failure,
        updated_at=now,
    )


def _load(document_id, revision_id):
    document = (
        KnowledgeDocument.objects.select_related('organization')
        .filter(pk=document_id)
        .first()
    )
    if document is None:
        return None, None
    revision = DocumentRevision.objects.filter(
        pk=revision_id, document=document
    ).first()
    return document, revision


def _chunk_records(revision, chunks, chunks_embedded):
    records = []
    for chunk, vector in zip(chunks, chunks_embedded):
        records.append(
            DocumentChunk(
                revision=revision,
                chunk_index=chunk.index,
                chunk_id=f'{revision.id.hex[:12]}-c{chunk.index:04d}',
                text=chunk.text,
                embedding=vector,
                page_number=chunk.page_number,
                section_title=(chunk.section_title or '')[:255] or None,
                start_offset=chunk.start_offset,
                end_offset=chunk.end_offset,
                metadata=chunk.metadata,
            )
        )
    return records


def process_revision(
    document,
    revision,
    *,
    worker=None,
    force=False,
    text=None,
    pages=None,
    extractor=None,
):
    """Process one immutable revision and return a small result dictionary."""
    if revision.status == DocumentRevision.STATUS_READY and not force:
        if revision.chunks.exists():
            return {'status': 'skipped', 'reason': 'already_processed'}
    if document.approval_status == KnowledgeDocument.APPROVAL_ARCHIVED:
        return {'status': 'skipped', 'reason': 'archived'}

    DocumentRevision.objects.filter(pk=revision.pk).update(
        status=DocumentRevision.STATUS_PROCESSING,
        error_message='',
    )
    KnowledgeDocument.objects.filter(pk=document.pk).update(
        processing_status=KnowledgeDocument.PROCESSING_PROCESSING,
        processing_error='',
    )
    if worker:
        worker.heartbeat(10, 'Extracting text')

    extracted = text if text is not None else revision.extracted_text
    extracted_pages = pages
    extractor_name = extractor or ''
    page_count = len(pages or []) or (1 if (extracted or '').strip() else 0)
    if extracted is None or not str(extracted).strip():
        if not revision.file:
            raise PipelineError(
                'original_missing',
                'The document has no original file to process.',
            )
        with materialize_original(revision.file) as path:
            digest, size = hash_original(revision.file)
            if revision.content_hash and digest != revision.content_hash:
                raise PipelineError(
                    'original_changed',
                    'The stored original no longer matches this revision.',
                )
            if worker:
                worker.heartbeat(25, 'Extracting text')
            result = extract_file(path, document.file_type)
        extracted = result.text
        extracted_pages = result.pages
        extractor_name = result.extractor
        page_count = result.page_count

    if not (extracted or '').strip():
        raise PipelineError(
            'no_text', 'No extractable text was found in the document.'
        )

    # Manual articles and plain text have no real pagination; give their
    # chunks page 1 so citations always have a stable source location.
    if not extracted_pages:
        extracted_pages = [{'page': 1, 'text': extracted}]
        page_count = page_count or 1

    if worker:
        worker.heartbeat(45, 'Chunking text')
    chunks = chunk_text(
        extracted,
        max_tokens=settings.INGESTION_CHUNK_TOKENS,
        overlap_tokens=settings.INGESTION_CHUNK_OVERLAP_TOKENS,
        pages=extracted_pages,
    )
    if not chunks:
        raise PipelineError(
            'no_text', 'No extractable text was found in the document.'
        )

    if worker:
        worker.heartbeat(55, 'Generating embeddings')

    def on_batch(done, total):
        if worker and total:
            worker.heartbeat(
                55 + int(35 * done / total),
                f'Embedding {done}/{total} chunks',
            )

    embedding = embed_texts([chunk.text for chunk in chunks], on_progress=on_batch)
    if len(embedding.vectors) != len(chunks):
        raise PipelineError(
            'embedding_count_mismatch',
            'The embedding provider returned an unexpected result count.',
        )

    now = timezone.now()
    with transaction.atomic():
        current_document = (
            KnowledgeDocument.objects.select_for_update()
            .filter(pk=document.pk)
            .first()
        )
        current_revision = (
            DocumentRevision.objects.select_for_update()
            .filter(pk=revision.pk, document=current_document)
            .first()
            if current_document
            else None
        )
        if current_document is None or current_revision is None:
            return {'status': 'skipped', 'reason': 'deleted'}
        if (
            current_document.approval_status
            == KnowledgeDocument.APPROVAL_ARCHIVED
        ):
            return {'status': 'skipped', 'reason': 'archived'}

        DocumentChunk.objects.filter(revision=current_revision).delete()
        records = _chunk_records(current_revision, chunks, embedding.vectors)
        DocumentChunk.objects.bulk_create(records, batch_size=250)
        current_revision.extracted_text = extracted
        current_revision.word_count = len(extracted.split())
        current_revision.embedding_model = embedding.model
        current_revision.embedding_dimensions = embedding.dimensions
        current_revision.status = DocumentRevision.STATUS_READY
        current_revision.error_message = ''
        current_revision.extractor = extractor_name[:60]
        current_revision.page_count = page_count or None
        current_revision.processed_at = now
        current_revision.save(
            update_fields=[
                'extracted_text',
                'word_count',
                'embedding_model',
                'embedding_dimensions',
                'status',
                'error_message',
                'extractor',
                'page_count',
                'processed_at',
            ]
        )
        current_document.processing_status = KnowledgeDocument.PROCESSING_READY
        current_document.processing_error = ''
        current_document.processed_at = now
        current_document.save(
            update_fields=[
                'processing_status',
                'processing_error',
                'processed_at',
                'updated_at',
            ]
        )

    if worker:
        worker.heartbeat(95, 'Saving chunks')
    return {
        'status': 'ready',
        'chunks': len(chunks),
        'words': len(extracted.split()),
        'embedding_model': embedding.model,
        'embedding_dimensions': embedding.dimensions,
    }


def process_revision_safely(document, revision, **kwargs):
    """Process and persist failure state without raising from a request."""
    try:
        return process_revision(document, revision, **kwargs)
    except (PipelineError, ExtractionError, EmbeddingError, StorageError) as error:
        mark_failed(document, revision, error)
        return {'status': 'failed', 'error': _error_text(error)}


def process_revision_sync(document, revision):
    """Process a small manual article synchronously, then queue retries."""
    result = process_revision_safely(document, revision)
    if result.get('status') == 'failed':
        from jobs_app import queue as job_queue
        from jobs_app.models import Job

        job_queue.enqueue(
            document.organization,
            Job.TYPE_INGEST_DOCUMENT,
            {
                'document_id': str(document.id),
                'revision_id': str(revision.id),
            },
            dedupe_key=f'retry:{revision.id}',
        )
    return result
