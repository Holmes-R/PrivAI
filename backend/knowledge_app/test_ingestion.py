"""Tests for upload validation, extraction, chunking, ingestion and cleanup."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase, override_settings
from rest_framework import status

from jobs_app.models import Job
from jobs_app.runner import JobWorker

from .eligibility import eligible_documents
from .ingestion import pipeline
from .ingestion.chunking import chunk_text
from .ingestion.embeddings import HashingEmbedder, get_embedder
from .ingestion.extract import extract_file
from .ingestion.validation import InvalidUpload, validate_upload
from .models import (
    DocumentChunk,
    DocumentRevision,
    KnowledgeDocument,
)
from .tests import KnowledgeApiTestCase

INGEST_OVERRIDES = {
    'EMBEDDING_PROVIDER': 'hashing',
    'INGESTION_SUBPROCESS': False,
}


class ChunkingTests(SimpleTestCase):
    def test_chunks_cover_text_with_offsets_and_overlap(self):
        text = (
            '# Reset procedure\n\n'
            + ('Step one checks the service status. ' * 40)
            + '\n\n# Escalation\n\n'
            + ('If the service is still down, escalate to on-call. ' * 40)
        )
        chunks = chunk_text(text, max_tokens=80, overlap_tokens=20)
        self.assertGreater(len(chunks), 2)
        self.assertEqual(
            [chunk.index for chunk in chunks], list(range(len(chunks)))
        )
        for chunk in chunks:
            self.assertEqual(text[chunk.start_offset:chunk.end_offset], chunk.text)
            self.assertGreater(chunk.metadata['token_estimate'], 0)
        self.assertEqual(chunks[0].section_title, 'Reset procedure')
        self.assertEqual(chunks[-1].section_title, 'Escalation')
        # Overlap means the next chunk starts before the previous end.
        self.assertLess(chunks[1].start_offset, chunks[0].end_offset)

    def test_page_numbers_follow_the_page_map(self):
        pages = [
            {'page': 1, 'text': 'Alpha beta gamma. ' * 30},
            {'page': 2, 'text': 'Delta epsilon zeta. ' * 30},
        ]
        text = '\n\n'.join(page['text'] for page in pages)
        chunks = chunk_text(text, max_tokens=60, overlap_tokens=10, pages=pages)
        self.assertEqual(chunks[0].page_number, 1)
        self.assertEqual(chunks[-1].page_number, 2)

    def test_empty_text_produces_no_chunks(self):
        self.assertEqual(chunk_text('   ', max_tokens=40), [])


class ValidationTests(SimpleTestCase):
    def upload(self, name, content):
        return SimpleUploadedFile(name, content)

    def test_plain_text_and_markdown_are_accepted(self):
        self.assertEqual(
            validate_upload(self.upload('guide.txt', b'Hello')).file_type, 'txt'
        )
        self.assertEqual(
            validate_upload(self.upload('guide.md', b'# Hello')).file_type,
            'markdown',
        )

    def test_fake_pdf_is_rejected(self):
        with self.assertRaises(InvalidUpload) as caught:
            validate_upload(self.upload('guide.pdf', b'not a pdf'))
        self.assertEqual(caught.exception.code, 'invalid_file')

    def test_binary_text_is_rejected(self):
        with self.assertRaises(InvalidUpload) as caught:
            validate_upload(self.upload('guide.txt', b'hi\x00there'))
        self.assertEqual(caught.exception.code, 'invalid_file')

    def test_unknown_extension_is_rejected(self):
        with self.assertRaises(InvalidUpload) as caught:
            validate_upload(self.upload('guide.exe', b'MZ'))
        self.assertEqual(caught.exception.code, 'unsupported_file_type')

    @override_settings(DOCUMENT_MAX_BYTES=10)
    def test_size_limit_is_enforced(self):
        with self.assertRaises(InvalidUpload) as caught:
            validate_upload(self.upload('guide.txt', b'x' * 11))
        self.assertEqual(caught.exception.code, 'file_too_large')

    def test_declared_type_must_match(self):
        with self.assertRaises(InvalidUpload) as caught:
            validate_upload(
                self.upload('guide.txt', b'Hello'), declared_type='pdf'
            )
        self.assertEqual(caught.exception.code, 'file_type_mismatch')


class EmbeddingTests(SimpleTestCase):
    def test_hashing_embedder_is_deterministic_and_normalized(self):
        embedder = HashingEmbedder()
        first = embedder.embed(['Reset the widget'])[0]
        second = embedder.embed(['Reset the widget'])[0]
        self.assertEqual(first, second)
        self.assertEqual(len(first), 1536)
        magnitude = sum(value * value for value in first) ** 0.5
        self.assertAlmostEqual(magnitude, 1.0, places=5)

    @override_settings(EMBEDDING_PROVIDER='hashing')
    def test_provider_selection(self):
        self.assertEqual(get_embedder().model, 'hashing-1536')


class ExtractionTests(SimpleTestCase):
    def test_inline_text_extraction(self):
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as handle:
            handle.write('Hello support')
            path = handle.name
        try:
            result = extract_file(path, 'txt')
        finally:
            Path(path).unlink()
        self.assertEqual(result.text, 'Hello support')
        self.assertEqual(result.page_count, 1)

    @override_settings(INGESTION_SUBPROCESS=True)
    def test_subprocess_text_extraction(self):
        with tempfile.NamedTemporaryFile('w', suffix='.md', delete=False) as handle:
            handle.write('# Title\n\nBody')
            path = handle.name
        try:
            result = extract_file(path, 'markdown')
        finally:
            Path(path).unlink()
        self.assertIn('Body', result.text)
        self.assertEqual(result.extractor, 'native-text')

    def test_docx_extraction(self):
        from docx import Document

        buffer = io.BytesIO()
        document = Document()
        document.add_heading('Reset guide', level=1)
        document.add_paragraph('Press the reset button.')
        document.save(buffer)
        with tempfile.NamedTemporaryFile('wb', suffix='.docx', delete=False) as handle:
            handle.write(buffer.getvalue())
            path = handle.name
        try:
            result = extract_file(path, 'docx')
        finally:
            Path(path).unlink()
        self.assertIn('Press the reset button.', result.text)
        self.assertIn('Reset guide', result.sections)


class IngestionApiTests(KnowledgeApiTestCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp(prefix='privai-media-')
        self.override = override_settings(MEDIA_ROOT=self.tmp, **INGEST_OVERRIDES)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()

    def upload(self, name='guide.txt', content=b'Press reset.', **extra):
        payload = {
            'file': SimpleUploadedFile(name, content),
            'title': extra.pop('title', 'Uploaded guide'),
        }
        payload.update(extra)
        return self.client.post(
            self.url('knowledge/upload/'),
            payload,
            format='multipart',
        )

    def run_worker(self, queues=(Job.TYPE_INGEST_DOCUMENT,), max_jobs=5):
        worker = JobWorker(queues)
        return worker.run(max_jobs=max_jobs)

    def test_upload_runs_through_the_worker_and_can_be_approved(self):
        self.client.force_authenticate(self.agent)
        response = self.upload()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        document = KnowledgeDocument.objects.get(pk=response.data['id'])
        self.assertEqual(
            document.processing_status, KnowledgeDocument.PROCESSING_PENDING
        )
        self.assertEqual(document.active_revision, None)
        self.assertEqual(Job.objects.filter(status='queued').count(), 1)

        self.assertEqual(self.run_worker(), 1)
        document.refresh_from_db()
        revision = document.revisions.get()
        self.assertEqual(
            document.processing_status, KnowledgeDocument.PROCESSING_READY
        )
        self.assertEqual(revision.status, DocumentRevision.STATUS_READY)
        self.assertEqual(revision.extractor, 'native-text')
        self.assertGreater(revision.chunks.count(), 0)
        self.assertEqual(document.active_revision, None)

        self.client.force_authenticate(self.manager)
        approve = self.client.post(
            self.url(f'knowledge/{document.id}/approve/'), format='json'
        )
        self.assertEqual(approve.status_code, status.HTTP_200_OK)
        document.refresh_from_db()
        self.assertEqual(document.active_revision, 1)
        self.assertTrue(
            eligible_documents(self.organization).filter(pk=document.pk).exists()
        )

    def test_bad_uploads_do_not_create_documents(self):
        self.client.force_authenticate(self.agent)
        response = self.upload('guide.pdf', b'not a pdf')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error']['code'], 'validation_error')
        self.assertEqual(KnowledgeDocument.objects.count(), 0)

    @override_settings(DOCUMENT_MAX_BYTES=8)
    def test_size_limit_returns_a_safe_error(self):
        self.client.force_authenticate(self.agent)
        response = self.upload(content=b'x' * 20)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('limit', response.data['error']['detail'].lower())
        self.assertEqual(KnowledgeDocument.objects.count(), 0)

    def test_non_members_cannot_upload(self):
        self.client.force_authenticate(self.outsider)
        response = self.upload()
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_idempotency_key_returns_the_same_document(self):
        self.client.force_authenticate(self.agent)
        first = self.upload()
        second = self.upload()
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        self.assertNotEqual(first.data['id'], second.data['id'])

        keyed = self.client.post(
            self.url('knowledge/upload/'),
            {
                'file': SimpleUploadedFile('keyed.txt', b'Keyed upload'),
                'title': 'Keyed',
            },
            format='multipart',
            HTTP_IDEMPOTENCY_KEY='upload-key-1',
        )
        repeated = self.client.post(
            self.url('knowledge/upload/'),
            {
                'file': SimpleUploadedFile('keyed.txt', b'Keyed upload'),
                'title': 'Keyed',
            },
            format='multipart',
            HTTP_IDEMPOTENCY_KEY='upload-key-1',
        )
        self.assertEqual(keyed.status_code, status.HTTP_201_CREATED)
        self.assertEqual(repeated.status_code, status.HTTP_200_OK)
        self.assertEqual(keyed.data['id'], repeated.data['id'])
        self.assertEqual(
            Job.objects.filter(job_type=Job.TYPE_INGEST_DOCUMENT).count(), 3
        )

    def test_replacement_revision_keeps_the_published_revision_until_approval(self):
        self.client.force_authenticate(self.agent)
        created = self.upload()
        document = KnowledgeDocument.objects.get(pk=created.data['id'])
        self.run_worker()
        self.client.force_authenticate(self.manager)
        self.client.post(self.url(f'knowledge/{document.id}/approve/'))
        document.refresh_from_db()
        self.assertEqual(document.active_revision, 1)

        replacement = self.client.post(
            self.url(f'knowledge/{document.id}/upload/'),
            {
                'file': SimpleUploadedFile('guide.txt', b'Press reset twice.'),
            },
            format='multipart',
        )
        self.assertEqual(replacement.status_code, status.HTTP_201_CREATED)
        document.refresh_from_db()
        self.assertEqual(document.revision, 2)
        self.assertEqual(document.active_revision, 1)
        self.run_worker()
        document.refresh_from_db()
        self.assertEqual(document.processing_status, 'ready')
        self.assertEqual(document.active_revision, 1)
        self.assertTrue(
            eligible_documents(self.organization).filter(pk=document.pk).exists()
        )

        self.client.force_authenticate(self.manager)
        self.client.post(self.url(f'knowledge/{document.id}/approve/'))
        document.refresh_from_db()
        self.assertEqual(document.active_revision, 2)

    def test_failed_replacement_preserves_the_last_eligible_revision(self):
        self.client.force_authenticate(self.agent)
        created = self.upload()
        document = KnowledgeDocument.objects.get(pk=created.data['id'])
        self.run_worker()
        self.client.force_authenticate(self.manager)
        self.client.post(self.url(f'knowledge/{document.id}/approve/'))
        document.refresh_from_db()

        replacement = self.client.post(
            self.url(f'knowledge/{document.id}/upload/'),
            {'file': SimpleUploadedFile('guide.txt', b'Second revision')},
            format='multipart',
        )
        self.assertEqual(replacement.status_code, status.HTTP_201_CREATED)
        revision = document.revisions.get(revision=2)
        default_storage.delete(revision.file)

        self.run_worker()
        document.refresh_from_db()
        revision.refresh_from_db()
        self.assertEqual(document.processing_status, 'failed')
        self.assertIn('original_missing', document.processing_error)
        self.assertEqual(document.active_revision, 1)
        self.assertEqual(revision.status, 'failed')
        self.assertTrue(
            eligible_documents(self.organization).filter(pk=document.pk).exists()
        )
        job = Job.objects.filter(job_type=Job.TYPE_INGEST_DOCUMENT).order_by(
            '-created_at'
        ).first()
        self.assertEqual(job.status, 'queued')

    def test_purge_queues_cleanup_and_a_stale_job_cannot_restore_content(self):
        self.client.force_authenticate(self.agent)
        created = self.upload()
        document = KnowledgeDocument.objects.get(pk=created.data['id'])
        ingest_job = Job.objects.get(job_type=Job.TYPE_INGEST_DOCUMENT)
        stored_file = document.revisions.get().file

        self.client.force_authenticate(self.manager)
        purge = self.client.delete(self.url(f'knowledge/{document.id}/purge/'))
        self.assertEqual(purge.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(KnowledgeDocument.objects.filter(pk=document.pk).exists())
        self.assertTrue(
            Job.objects.filter(job_type=Job.TYPE_CLEANUP_FILE).exists()
        )

        self.run_worker((Job.TYPE_INGEST_DOCUMENT,))
        ingest_job.refresh_from_db()
        self.assertEqual(ingest_job.status, 'succeeded')
        self.assertEqual(ingest_job.result.get('reason'), 'deleted')

        self.run_worker((Job.TYPE_CLEANUP_FILE,))
        self.assertFalse(default_storage.exists(stored_file))
        self.assertEqual(
            DocumentChunk.objects.filter(revision__document_id=document.pk).count(),
            0,
        )

    def test_status_endpoint_is_tenant_scoped(self):
        self.client.force_authenticate(self.agent)
        created = self.upload()
        document_id = created.data['id']
        response = self.client.get(
            self.url(f'knowledge/{document_id}/status/')
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['job']['status'], 'queued')

        self.client.force_authenticate(self.outsider)
        hidden = self.client.get(self.url(f'knowledge/{document_id}/status/'))
        self.assertEqual(hidden.status_code, status.HTTP_404_NOT_FOUND)

    def test_reprocess_requeues_a_ready_revision(self):
        self.client.force_authenticate(self.agent)
        created = self.upload()
        document = KnowledgeDocument.objects.get(pk=created.data['id'])
        self.run_worker()
        response = self.client.post(
            self.url(f'knowledge/{document.id}/reprocess/')
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        document.refresh_from_db()
        self.assertEqual(document.processing_status, 'pending')
        self.assertEqual(
            Job.objects.filter(status='queued').count(), 1
        )

    def test_manual_article_is_chunked_immediately(self):
        self.client.force_authenticate(self.agent)
        document = self.create_article(content='Reset the widget.')
        revision = document.revisions.get()
        self.assertEqual(revision.status, DocumentRevision.STATUS_READY)
        self.assertEqual(revision.chunks.count(), 1)
        self.assertEqual(revision.embedding_dimensions, 1536)
        self.assertEqual(document.processing_status, 'ready')


class PipelineFailureTests(KnowledgeApiTestCase):
    def test_processing_a_deleted_document_is_skipped(self):
        self.client.force_authenticate(self.agent)
        document = self.make_document(
            file_type=KnowledgeDocument.FILE_TYPE_ARTICLE,
            processing_status=KnowledgeDocument.PROCESSING_PENDING,
        )
        revision = DocumentRevision.objects.create(
            document=document,
            revision=1,
            file='',
            file_size_bytes=1,
            content_hash='a' * 64,
            extracted_text='Text',
            status=DocumentRevision.STATUS_PENDING,
        )
        document.delete()
        result = pipeline.process_revision(document, revision)
        self.assertEqual(result['status'], 'skipped')
        self.assertEqual(result['reason'], 'deleted')
