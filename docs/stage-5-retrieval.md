# Stage 5 — Shared hybrid retrieval

`knowledge_app/retrieval.py` is the single service that produces evidence for
search, drafting and any future answer flow. Search and generation must call
it instead of querying chunks directly, so they cannot disagree about approval,
expiry, release ranges or customer restrictions.

## Ranking

The service builds three ranked candidate lists and fuses them with reciprocal
rank fusion (`score += 1 / (60 + rank)`):

1. **Exact identifiers** — error codes, versions, ticket IDs and similar tokens
   are matched with `icontains` and ranked by hit count. This is what makes
   `ERR-4421` and `v2.3.1` findable even when full-text stemming would miss them.
2. **Full-text** — PostgreSQL uses `websearch_to_tsquery('english', ...)` and
   `ts_rank` against the GIN index created in migration 0001. SQLite (tests and
   local development) requires every token and ranks by frequency.
3. **Vector similarity** — PostgreSQL orders chunks by `embedding <=> query`
   (exact scan; no approximate index is enabled until benchmarks justify it).
   SQLite computes cosine similarity in process over a bounded candidate set.

Exact vector search runs first by design. Approximate indexes and rerankers stay
disabled until evaluation shows they help; no evaluation harness exists yet.

## Eligibility and tenancy

Candidate chunks are always filtered by:

- `eligible_documents(...)`, the same service used by the document API:
  approved status, non-null active revision, unexpired, active organization,
  release rules, customer restrictions and optional customer-visible-only.
- `revision.revision == document.active_revision` and `revision.status='ready'`.
- The organization resolved from the caller's membership.

A document replacement that is still processing keeps serving its previous
active revision, so retrieval remains correct during replacement. Archived,
deleted, draft and expired documents never appear.

## Result shaping

Each evidence row carries:

- `chunk_id` (stable citation ID), `document_id`, `title`, `revision`
- `text`, `score`, `page_number`, `section_title`, `start_offset`, `end_offset`
- `classification` and the `strategies` that found it

Results are deduplicated by normalized text and by overlapping source offsets
within the same revision; the overlap threshold is 60% of the smaller passage.
The final list is bounded by `RETRIEVAL_FINAL_LIMIT` (default 10, API max 50).

## API

`GET /api/v2/organizations/<org_id>/knowledge/search/` (support agent and above)

| Parameter | Meaning |
| --- | --- |
| `q` | Required query, 2–500 characters. |
| `release` | Optional release UUID; must belong to the organization. |
| `customer` | Optional customer UUID; must belong to the organization. |
| `audience` | `team` (default) or `customer`. `customer` forces customer-visible evidence only. |
| `limit` | 1–50; defaults to `RETRIEVAL_FINAL_LIMIT`. |
| `diagnostics` | Knowledge manager and above only; returns candidate counts, per-strategy counts, elapsed time and vector errors. |

Response:

```json
{
  "query": "reset button",
  "count": 1,
  "results": [
    {
      "chunk_id": "…-c0000",
      "document_id": "…",
      "title": "Reset guide",
      "revision": 1,
      "text": "Hold the reset button for ten seconds.",
      "score": 0.032787,
      "page_number": 1,
      "section_title": "Service reset",
      "classification": "internal_only",
      "strategies": ["full_text", "vector"]
    }
  ],
  "diagnostics": {"full_text": 1, "vector": 1, "returned": 1}
}
```

Unknown or cross-tenant `release`/`customer` IDs return `validation_error` 400.
Non-members get 404. Diagnostics requested by a support agent return 403.

## Settings

| Setting | Default | Notes |
| --- | --- | --- |
| `RETRIEVAL_CANDIDATES` | 40 | Candidates per strategy before fusion. |
| `RETRIEVAL_FINAL_LIMIT` | 10 | Default evidence count. |
| `RETRIEVAL_VECTOR_CANDIDATES` | 2000 | Bound for in-process SQLite cosine. |
| `RETRIEVAL_VECTOR_ENABLED` | True | Disable vector search for lexical-only operation. |

## Frontend

The knowledge list has an **Evidence search** card that calls the endpoint and
shows the matched document, revision, page/section, score, strategies and
customer-visible badge. Passage text is rendered as text, never as HTML.

## Verification status

Verified on SQLite with `knowledge_app.test_retrieval` (14 tests) and the full
B2B suite: exact identifiers, full-text, vector fusion, drafts/archived/expired
exclusion, release intervals, customer restrictions and audience, tenant
isolation, diagnostics gating, query validation and deduplication. TypeScript
type-check and the Vite build pass.

Not verified here:

- PostgreSQL `websearch_to_tsquery`/`ts_rank` and `embedding <=> vector`
  execution; both SQL branches need a PostgreSQL + pgvector run.
- Retrieval quality with real OpenAI embeddings; tests use the deterministic
  hashing embedder.
- Approximate pgvector indexes and reranking (intentionally not enabled).
