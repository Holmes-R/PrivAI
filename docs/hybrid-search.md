# Hybrid search pilot

`SEARCH_MODE=vector` is the deployment default. On PostgreSQL, set `SEARCH_MODE=lexical` or `SEARCH_MODE=hybrid` after applying migrations and running `python backend/manage.py backfill_search_passages`. The backfill copies active Chroma passages into SQL and can be retried. New and replacement revisions write both stores during ingestion. SQLite remains available with vector mode.

Lexical retrieval uses PostgreSQL English full-text matching and ranking with a calibrated minimum rank of `0.03` (`LEXICAL_MIN_RANK`). Letter-and-digit identifiers and numeric identifiers of at least six digits require an exact identifier match. Hybrid mode combines lexical and vector ranks with reciprocal rank fusion, using `1/(60 + rank)` from each list. Results with the same document, revision and chunk ID accumulate both contributions. Existing overlap deduplication then runs before the top five are returned. The active document revision and the caller's workspace and source grants continue to control the final response. No reranker is enabled.

Run `cd backend && python manage.py evaluate_hybrid --repetitions 20 --output /tmp/hybrid-results.json` against a disposable PostgreSQL database. The command creates synthetic TXT, PDF and DOCX documents and removes them afterward. It reports recall@5, support of citations in a fixed mocked answer, correct refusals, p95 latency and process RSS by retrieval mode and query category. It uses a deterministic hashing embedder and in-memory vector store to keep the comparison repeatable. The latency measures PostgreSQL and the retrieval logic. It does not measure production neural embedding or remote Chroma latency.

The 20-repetition synthetic run on 2026-12-03 yielded the following results. The p95 values are milliseconds and include the search path for each category.

| Mode | Category | Recall@5 | Supported citations | Correct refusals | p95 |
|---|---|---:|---:|---:|---:|
| Vector | Exact ID | 100% | 100% | — | 9.3 |
| Lexical | Exact ID | 100% | 100% | — | 3.3 |
| Hybrid | Exact ID | 100% | 100% | — | 14.9 |
| Vector | Natural language | 50% | 50% | — | 8.5 |
| Lexical | Natural language | 100% | 50% | — | 27.5 |
| Hybrid | Natural language | 100% | 50% | — | 29.4 |
| Vector | Cross document | 100% | 0% | — | 6.0 |
| Lexical | Cross document | 0% | 0% | — | 16.0 |
| Hybrid | Cross document | 100% | 0% | — | 23.7 |
| Vector | Unanswerable | — | — | 100% | 9.3 |
| Lexical | Unanswerable | — | — | 100% | 10.5 |
| Hybrid | Unanswerable | — | — | 100% | 22.7 |

The fixed answer cites the first ranked passage for a one-source question and the first two passages in order for a cross-document question. This is stricter than recall, which only requires the passages to appear within five results. The synthetic run did not establish a cross-document citation improvement, so the default stays on vector. Peak process RSS in this run was approximately 350 MiB for all three modes, with no measurable per-mode growth at this corpus size.

Run `cd backend && python manage.py benchmark_hybrid_mixed --iterations 10` to interleave search requests, uploads and mocked SharePoint updates through the Django and ingestion paths. A local run measured p95 search at 32.5 ms, upload acknowledgment at 29.2 ms, indexing at 42.6 ms and connector update at 64.6 ms. Connector updates were the largest measured operation. The benchmark records upload acknowledgment before running queued indexing jobs, so it separates response time from worker time. It uses a local fake embedding model, temporary Chroma storage and mocked Graph. Repeat it with deployment services and real workload sizes before using these timings for capacity planning.

To roll back search behavior, set `SEARCH_MODE=vector` on every web process and restart them. Keep the SQL passage table until the next release so interrupted ingestions can retry. Back up SQL and Chroma together before dropping the passage index.
