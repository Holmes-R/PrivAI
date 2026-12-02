# Retrieval evaluation

The evaluation harness measures the shared retrieval path used by search and
Q&A: tokenizer-aware chunking, revision filtering, overlap deduplication,
cutoff selection, and structured citation location.

Run it with:

```bash
cd backend
DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(50))')" \
  python manage.py evaluate_retrieval
```

`--json`, `--scope document`, `--no-calibration`, and `--output PATH` are also
available. The command is deterministic and does not require a model download.

## Corpus

The corpus is generated into a temporary directory; no customer or private
document text is committed. It contains three target documents and five
lexical distractors:

| Document | Format | Structure exercised |
|---|---|---|
| Refund Policy | TXT | Markdown headings; answer near the end of a long escalation section |
| Kestrel Vendor Agreement | PDF | Three pages; exact identifiers `Kestrel-7` and `PO-2026-0042`; renewal notice |
| Travel Handbook | DOCX | Heading hierarchy and a table (`EMEA = 120 EUR`); approval rule |
| Refund FAQ, Vendor Terms, Travel FAQ, Procurement Guide, Expense Policy | TXT | Lexical distractors that share vocabulary with the questions |

Nine questions cover paraphrases, exact identifiers, a near-end answer, and two
unanswerable questions (parental leave and parking). Retrieval runs across the
whole corpus so distractors can compete with the target evidence.

## Results

Measured on 2026-12-02 with the deterministic lexical `HashingEmbedder`
(512 dimensions) and the in-memory store. `Recall@5` counts questions whose
answer marker appears in one of the five returned chunks. `Supported citation
rate` counts answers whose `[Source N]` points at returned evidence.
`Correct refusal rate` counts unanswerable questions that return no evidence.
`Citation location accuracy` checks the cited chunk's page or section against
the expected location.

| Metric | Legacy pipeline | Current pipeline |
|---|---:|---:|
| Recall@5 | 100.00% | 100.00% |
| Supported citation rate | 100.00% | 100.00% |
| Correct refusal rate | 0.00% | 100.00% |
| Citation location accuracy | 0.00% | 100.00% |

The legacy pipeline had no score cutoff, so it returned low-scoring evidence for
both unanswerable questions (0% refusal). It also had no page or section
metadata, so no citation could be located precisely (0% location accuracy). The
current pipeline refuses both unanswerable questions and locates every cited
answer.

Recall is unchanged at 100% on this corpus. The lexical embedder already ranks
the correct passage in the top five for all seven answerable questions, so this
dataset cannot demonstrate a recall gain. It does demonstrate that the new
chunking and cutoff do not lose recall while adding refusals and location
metadata.

## Cutoff calibration

`RETRIEVAL_MIN_SCORE` is an absolute similarity floor and
`RETRIEVAL_SCORE_MARGIN` is the allowed drop from the best hit. The sweep holds
one value at its configured default while varying the other:

| min_score | Recall@5 | Correct refusals | Location |
|---:|---:|---:|---:|
| 0.00 | 100.00% | 0.00% | 100.00% |
| 0.05 | 100.00% | 0.00% | 100.00% |
| 0.10 | 100.00% | 100.00% | 100.00% |
| 0.15 | 100.00% | 100.00% | 100.00% |
| 0.20 | 100.00% | 100.00% | 100.00% |
| 0.25 | 57.14% | 100.00% | 100.00% |
| 0.30 | 42.86% | 100.00% | 100.00% |
| 0.35 | 42.86% | 100.00% | 100.00% |

| margin | Recall@5 | Correct refusals | Location |
|---:|---:|---:|---:|
| 0.10 | 71.43% | 100.00% | 100.00% |
| 0.15 | 85.71% | 100.00% | 100.00% |
| 0.20 | 85.71% | 100.00% | 100.00% |
| 0.25 | 100.00% | 100.00% | 100.00% |
| 0.30 | 100.00% | 100.00% | 100.00% |
| 0.35 | 100.00% | 100.00% | 100.00% |

The deployed defaults are `RETRIEVAL_MIN_SCORE=0.1` and
`RETRIEVAL_SCORE_MARGIN=0.25`. The floor is the lowest value that refuses both
unanswerable questions without losing recall; the margin is the smallest value
that keeps all answerable questions. Both are deliberately conservative: the
margin never widens below the best hit by more than 0.25.

## Limitations

- The harness uses a hashed bag-of-words embedder, not the production
  `all-MiniLM-L6-v2` model, because torch/sentence-transformers are not
  available in this environment. Absolute scores and the calibrated cutoff are
  therefore not production numbers.
- The corpus is small and synthetic. It is a regression guard for chunking,
  filtering, deduplication, refusal, and citation location, not a substitute
  for an evaluation on real, permissioned documents.
- Legacy refusal is 0% by construction: the legacy path had no cutoff. This
  makes the before/after refusal comparison directional rather than
  statistically precise.
- `test_browser` cannot run here because `playwright` is not installed; the
  citation UI is covered by static inspection rather than browser automation.

Before changing the embedding model or deploying to a new corpus, re-run the
command and recalibrate `RETRIEVAL_MIN_SCORE` and `RETRIEVAL_SCORE_MARGIN`.

## Deployment and rollback

1. Apply migration `document_app.0004_document_chunk_format`.
2. Deploy the application. Existing revisions keep serving with their original
   chunk metadata; retrieval reads both legacy `document_id` chunks and new
   `revision_key` chunks.
3. Reindex in the background. The active revision stays readable until the new
   revision is published:

   ```bash
   python manage.py reindex_documents --dry-run
   python manage.py reindex_documents --limit 100
   ```

   Omit `--limit` to process everything. `--document`, `--user`, `--all`, and
   `--run` are available; `--run` executes jobs synchronously instead of
   waiting for Celery.
4. Verify with `python manage.py evaluate_retrieval` and spot-check citations
   in Q&A and history.

Rollback is safe for code: the migration only adds `chunk_format` with a
default of `0`, and the previous code ignores the field. Chunks written in the
new format remain in the user collection; the previous code cannot read them,
so keep the old revision-0 collection intact until rollback is no longer
possible, or rebuild the index from the previous release. Reverting the
migration requires `python manage.py migrate document_app 0003_worker_jobs`
after confirming no new-format chunks are needed.
