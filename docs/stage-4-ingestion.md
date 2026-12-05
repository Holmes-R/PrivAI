# Stage 4 — Durable ingestion

Stage 4 turns uploaded files and manual articles into immutable, retrieval-ready
revisions. It runs on `privai_django.settings_b2b` and uses PostgreSQL for the
job queue, Django storage for private originals, and OpenAI embeddings in
production. Local development and tests use a deterministic hashing embedder.

## Pipeline

1. **Validate** (`knowledge_app/ingestion/validation.py`): extension and magic
   bytes decide the type; the declared type is only a cross-check. PDF must start
   with `%PDF-`, DOCX must be a ZIP containing `word/document.xml`, text must be
   valid UTF-8 without NUL bytes. Size, PDF-page and expanded-DOCX limits are
   enforced before any document row is created.
2. **Store** the original through Django storage under
   `knowledge/<org>/<document>/r<revision>/<filename>`.
3. **Queue** one `ingest_document` job per revision in the same transaction that
   records the revision. The job payload carries document/revision IDs, so a
   deleted document cannot be resurrected by a stale job.
4. **Extract** in a bounded subprocess (`extract_worker.py`) so a pathological
   file can time out without blocking the web or worker process. `PDF_EXTRACTOR`
   selects `docling`, `pdfplumber`, or `auto`. In `auto`, Docling is preferred
   when installed; text PDFs fall back to pdfplumber. Scanned PDFs require
   Docling with OCR; pdfplumber alone is not an OCR engine.
5. **Chunk** deterministically by an estimated token budget with overlap,
   source offsets, page numbers and Markdown section titles (`chunking.py`).
6. **Embed** in bounded batches. Production uses
   `text-embedding-3-small` (1,536 dimensions); model and dimensions are stored
   on the revision for every chunk.
7. **Publish** in a short transaction that re-checks the document and revision
   still exist and are not archived. Chunks, extracted text, word count,
   extractor, page count and timestamps are written together.

Only a `ready` revision can be approved. An approved document keeps serving its
previous active revision until a replacement revision is processed *and*
explicitly re-approved. A failed replacement leaves the previous eligible
revision in place and records `processing_status='failed'` with a safe message.

## Job queue

`jobs_app/queue.py` implements the durable queue:

- Claims use `FOR UPDATE SKIP LOCKED` on PostgreSQL; SQLite uses a
  transactional compare-and-set for development and CI.
- Every claim gets a UUID token, an attempt increment and a lease.
- Heartbeats extend the lease and can report progress.
- Failures requeue with exponential backoff up to `max_attempts`; only the
  current token can heartbeat, succeed or fail.
- `recover_expired()` requeues or fails jobs whose worker stopped heartbeating.

Queue partitions are `ingestion`, `embeddings`, `cleanup`, `maintenance` and
`all`. Run separate processes in production so a large PDF cannot delay cleanup.

## API

All routes are under `/api/v2/organizations/<org_id>/knowledge/`.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `upload/` | Multipart upload of a new document (`file`, optional `title`, `classification`, `file_type` cross-check). Supports `Idempotency-Key`. |
| `POST` | `<document_id>/upload/` | Multipart replacement revision; same file type is required. |
| `POST` | `<document_id>/reprocess/` | Queue the latest revision again. |
| `GET` | `<document_id>/status/` | Processing status, revision status and latest job progress. |
| `DELETE` | `<document_id>/purge/` | Permanently delete the row; cleanup jobs are queued before the cascade. |

Document responses and revision responses include `processing_status`,
`processing_error`, `processed_at`, `status`, `extractor` and `page_count`.

Supported formats: PDF, DOCX, TXT, Markdown and manual articles. Manual
articles are chunked and embedded synchronously; a provider failure is recorded
and a retry job is queued rather than failing the edit.

## Commands

Run from `backend/` with the B2B settings module:

```bash
export DJANGO_SETTINGS_MODULE=privai_django.settings_b2b

# Ingestion and cleanup workers (separate processes).
python manage.py run_worker --queues=ingestion
python manage.py run_worker --queues=cleanup

# Drain available jobs once (tests/small repairs).
python manage.py run_worker --queues=all --once

# Requeue expired leases; --watch keeps scanning.
python manage.py recover_jobs
python manage.py recover_jobs --watch

# Rebuild embeddings from originals (never reused across models).
python manage.py reindex_knowledge --dry-run
python manage.py reindex_knowledge --limit 100
python manage.py reindex_knowledge --document <uuid> --run-now
```

## Settings

| Setting | Default | Notes |
| --- | --- | --- |
| `JOB_LEASE_SECONDS` | 300 | Claim lease length. |
| `JOB_MAX_ATTEMPTS` | 3 | Bounded retries per job. |
| `JOB_RETRY_BACKOFF_SECONDS` | 5 | Base backoff, doubled per attempt. |
| `INGESTION_SUBPROCESS` | `not DEBUG` | Run extraction out of process. |
| `INGESTION_SUBPROCESS_TIMEOUT_SECONDS` | 300 | Hard extraction timeout. |
| `INGESTION_MAX_EXTRACTED_CHARS` | 8,000,000 | Bound before chunking. |
| `INGESTION_CHUNK_TOKENS` | 400 | Estimated token budget per chunk. |
| `INGESTION_CHUNK_OVERLAP_TOKENS` | 60 | Overlap between chunks. |
| `INGESTION_EMBEDDING_BATCH_SIZE` | 64 | Texts per provider batch. |
| `EMBEDDING_PROVIDER` | `auto` | `openai`, `hashing` or `auto`. |
| `PDF_EXTRACTOR` | `auto` | `docling`, `pdfplumber` or `auto`. |
| `INGESTION_OCR_ENABLED` | `False` | Requires Docling for scanned PDFs. |

## Operations and failure handling

- **Purge/delete**: a `pre_delete` signal queues `cleanup_file` and
  `cleanup_index` before the row and its chunks cascade, so retries do not depend
  on the deleted record. Index cleanup is best-effort because chunks cascade;
  the job remains as an audit/retry record.
- **Stale workers**: the final write re-checks existence and archive state and
  returns `skipped` without writing chunks or publishing.
- **Original missing**: processing fails with `original_missing`; replacement
  uploads can recover the document without losing the active revision.
- **Provider failure**: the revision is marked `failed` with a fixed message;
  the job retries with backoff. No document text or provider payload is logged.
- **No long transactions**: parsing, file reads and provider calls happen outside
  database transactions.

## Verification status

Verified on SQLite with the B2B suite (`jobs_app` and
`knowledge_app.test_ingestion`, plus the full 141-test B2B run), Ruff, migration
drift, TypeScript type-check and the Vite production build.

Not verified in this environment:

- PostgreSQL `FOR UPDATE SKIP LOCKED` claim path under real concurrency.
- Docling installation, OCR quality and scanned-PDF handling; only the
  pdfplumber/native-text paths and the bounded subprocess were exercised.
- OpenAI embedding calls (the suite uses the deterministic hashing embedder).
- S3-compatible storage and large-file streaming behavior.
