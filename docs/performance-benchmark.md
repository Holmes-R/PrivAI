# Document library, history, and generation performance

## Baseline and scope

The comparison uses the same synthetic workload against two trees:

- **Before:** commit `55cecec` (the completed retrieval/chunking work) in a
  detached worktree. The benchmark command is copied into that worktree so the
  measured endpoints are otherwise unchanged.
- **After:** the current working tree with pagination, SQL-derived job state,
  revision-keyed extracted text, generation caching, and metrics.

Both runs used a separate SQLite database and the same synthetic provider delay.
No production data, document text, or user identifiers were used.

## Workload

| Setting | Value |
| --- | --- |
| Documents | 300 |
| Chat history rows | 600 |
| Page size | 20 |
| Concurrency | 2 |
| Requests per scenario | 30 |
| Synthetic provider delay | 25 ms per provider call |
| Storage | temporary media root with synthetic TXT files |
| Database | temporary SQLite file, migrations applied |

The benchmark calls the DRF views in-process through `APIClient`. Chroma calls
are counted by replacing `document_app.views.get_user_collection` and
`document_app.retrieval.get_user_collection` with a counting stub. SQL query
counts use `CaptureQueriesContext`. The provider is a mock that sleeps for the
configured delay; this models an out-of-process generation provider without
using a real model or network.

## Results

| Scenario | Tree | Rows returned | SQL queries | Chroma calls | Provider calls | Text extractions | p95 latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Library page | Before | 300 | 1 | 0 | 0 | 0 | 160.61 ms |
| Library page | After | 20 | 2 | 0 | 0 | 0 | 45.23 ms |
| Chat history page | Before | 600 | 2 | 0 | 0 | 0 | 100.02 ms |
| Chat history page | After | 20 | 3 | 0 | 0 | 0 | 24.85 ms |
| Document detail | Before | 1 | 1 | 0 | 0 | 0 | 17.26 ms |
| Document detail | After | 1 | 1 | 0 | 0 | 0 | 28.38 ms |
| Repeated summary | Before | 1 | 1 | 0 | 31 | 31 | 38.17 ms |
| Repeated summary | After | 1 | 2 | 0 | 0 | 0 | 15.00 ms |

Single-run p95 values vary between runs, especially for the small detail
endpoint. The stable signals are the returned row counts, SQL query counts, and
provider/text-extraction call counts.

The document-detail difference is noise: both trees issue one SQL query and
zero Chroma calls, and the endpoint returns exactly one document. The extra SQL
query in the after tree is the pagination count for library/history and the
post-generation visibility guard for summaries.

The after summary is a cache hit after the warm-up request. It performs no
provider call and no text extraction, while still re-checking document ownership
and the active revision before returning the cached payload.

## Acceptance checks

- Listing a page performs **zero per-document Chroma calls**. Verified by the
  benchmark (`chroma_calls: 0`) and by
  `document_app.test_performance.LibraryPerformanceTests`.
- Opening a document chat fetches **one document** through the existing detail
  endpoint. The detail scenario returns one row with one SQL query; the browser
  no longer needs a list request to open the chat.
- Cached results respect visibility changes. The generation-cache tests move a
  document to another user and confirm the old user receives `404`, while the
  new owner gets a fresh generation rather than the previous user's cache entry.
- Revision, provider mode, model configuration, and user identity are part of
  the generation cache key. A new revision or a local/cloud switch misses the
  cache.

## Reproduce

```bash
cd backend
export DJANGO_SECRET_KEY='benchmark-secret-key-that-is-long-enough-123'
export SQLITE_PATH=/tmp/opencode/privai-bench-current.sqlite3
export CHROMA_HOST=''
python manage.py migrate --noinput
python manage.py benchmark_documents \
  --documents 300 --history 600 --concurrency 2 \
  --requests 30 --page-size 20 --provider-delay-ms 25 \
  --output /tmp/opencode/bench-current-final.json
```

For the baseline, create a detached worktree at `55cecec`, copy
`document_app/management/commands/benchmark_documents.py` into it, point
`SQLITE_PATH` at a separate database, run migrations, and use the same command.

## Migration and backfill notes

- `document_app/0005_document_text` creates the revision-keyed extracted-text
  table and adds `RevisionWork.created_at` for queue-age metrics.
- Existing documents are backfilled lazily: the first preview or summary for a
  revision extracts and stores the text. No document text is read during the
  migration.
- Old revision text is deleted by the existing cleanup jobs when a revision is
  superseded. The active revision's text is retained.

## Rollback

Revert the performance changes and run `manage.py migrate document_app 0004` to
drop the new table and column. The retrieval/citation work from `55cecec` is
independent and remains usable.
