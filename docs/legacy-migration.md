# Legacy → B2B migration

`migrate_legacy` imports the old PrivAI database into the new product. It is
**dry-run by default** and only writes when `--apply` is passed.

```bash
cd backend
# Rehearsal: read everything, write nothing
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b \
  python manage.py migrate_legacy --json /tmp/migration-dry-run.json

# Real import (after a backup and a passing rehearsal)
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b \
  python manage.py migrate_legacy --apply --json /tmp/migration-apply.json
```

Run `inventory_legacy` first; the migration report is designed to be compared
with the inventory report via `--baseline`.

## Safety model

- Reads legacy tables through a static allow-list (`legacy_import/tables.py`).
- On PostgreSQL the legacy session is switched to `READ ONLY` unless the
  legacy alias is the same database as the target in apply mode. The report
  records `read_only_enforced`.
- Writes happen only under `--apply`; a dry run performs reads and filesystem
  checks only.
- Every created record gets an explicit row in `legacy_record_map`
  (`source_alias`, `entity_type`, `legacy_id` → `new_id`). Documents also carry
  a natural `legacy_source_id` unique per organization. Re-runs skip existing
  records instead of duplicating them.
- File copies happen **outside** database transactions. A failed row never
  leaves a transaction open during parsing or network calls.
- Reports contain counts, ids and reasons — never emails, titles, document
  text, file hashes, signed URLs or provider messages.

## What is imported

| Legacy | New | Notes |
| --- | --- | --- |
| `auth_app_userprofile` | `core_app.User` | Password hash copied verbatim; no rehash |
| `workspaces` | `core_app.Organization` | Slug is `name-ws<legacy_id>` |
| `workspace_memberships` | `core_app.Membership` | Roles mapped, see below |
| `documents` | `knowledge_app.KnowledgeDocument` | Always `draft` + `internal_only` |
| `document_texts` | `DocumentRevision.extracted_text` | One revision per legacy text revision |
| `chat_history` | `migration_app.LegacyConversation` | Archived, citations unverified |
| `feedback_app_globalquestion` | `LegacyConversation` | Tenant unknown → `needs_review` |
| `feedback_app_qualityreport` | `LegacyQualityReport` | Archived, not converted to feedback |

### Roles

| Legacy | New | Rationale |
| --- | --- | --- |
| owner | owner | Ownership is preserved exactly |
| editor | knowledge_manager | Managed documents but not members |
| viewer | support_agent | New product has no read-only role |

The report records the mapping. No role is ever escalated to `administrator`
or invented.

### Users and verification

The legacy app did not verify email addresses. By default an active legacy
user is imported as active with `email_verified_at` set to its legacy join
date, preserving the ability to log in with the existing password. Pass
`--require-email-verification` to import active users as inactive and
unverified instead (they must complete the verification flow before logging
in). Inactive users stay inactive. A user with no stored password hash is
imported with an unusable password and must reset it.

An existing new account with the same email is a **conflict** and is left
untouched unless `--adopt-existing-users` is passed, which only links the
mapping; it never copies the legacy password over an existing account.

### Organizations

Each legacy workspace becomes one organization with the deterministic slug
`<name>-ws<legacy_workspace_id>`. If an organization with that slug already
exists but no mapping row identifies it as the same import, the row is a
**conflict**. The importer never adopts an existing tenant by slug, because
that could merge unrelated ownership, documents, and billing. Resolve the
collision manually (rename the new organization or restore the mapping) and
re-run; the import is retry-safe.

### Documents

- `approval_status` is always `draft` and `classification` is always
  `internal_only`. Approval and customer visibility are never invented.
- `revision` and `active_revision` are preserved only when the corresponding
  revision exists. Because the document is a draft, it is not eligible for
  retrieval until a knowledge manager approves it.
- The current original is copied to
  `knowledge/<new_document_id>/r<revision>/<safe_name>` through Django's
  default storage. The copy is hashed and compared with the source.
- Missing, unreadable, escaping or conflicting originals are preserved as
  metadata with `requires_reupload=True` and no file. The document remains
  visible to internal staff but cannot be processed.
- Embeddings are **not** migrated (the old vectors lived in Chroma). An
  `ingest_document` job is queued for every document with a copied original,
  so the new pipeline rebuilds chunks and embeddings from the original.
- `--no-copy-files` marks every document for re-upload; `--no-enqueue`
  suppresses ingestion jobs.

### Conversations and quality reports

Old answers and citations were produced against the old index. They are
archived with `citation_status='unverified'` and are **never** used as
evidence, for retrieval, or for generation. Records whose tenant cannot be
determined (global questions, reports without a resolvable document) are
stored with `needs_review=True` and no organization; they are admin-only
archives and must be triaged manually.

## Reconciliation

The JSON report contains:

- `source_counts_before` / `source_counts_after` and `drift` (detects writes
  to the legacy database during the run).
- Per-entity `counts` (`created`, `skipped`, `adopted`, `conflict`, `failed`,
  `would_create`).
- `files`: `present`, `copied`, `reused`, `missing`, `hash_mismatch`,
  `outside_media_root`, `unreadable`, `copy_error`, `not_copied`.
- `conflicts` and `errors` capped at 200 entries, with ids and reasons only.
- `reconciliation.mapped_records` per entity, plus archived conversation and
  report totals.
- `run_id` when `--apply` was used; `migration_runs` stores the same report.

`--strict` exits `2` when conflicts, errors, drift, missing originals or hash
mismatches are present. Configuration errors exit `1`.

## Backup, cutover and rollback

1. **Rehearse.** Run `inventory_legacy` and `migrate_legacy` (dry run) against
   a restored copy. Resolve conflicts; do not proceed with unexplained
   missing originals.
2. **Freeze writes.** Put the legacy app into maintenance/read-only mode.
   Record the freeze time. No user, document, or conversation writes may occur
   in the old app after this point.
3. **Back up.** Take a consistent backup of the legacy SQL database, the
   legacy media root (or S3 prefix), and the target database. Store the
   inventory and dry-run reports with the backup.
4. **Apply.** Run `migrate_legacy --apply --json ...`. Keep the report. Verify
   `drift` is empty; if it is not, writes happened during the run and the
   import must be repeated from the backup.
5. **Reconcile.** Compare `source_counts_before` with `counts.created +
   counts.skipped`; compare file hashes; review `requires_reupload` and
   `needs_review` counts.
6. **Approve knowledge.** Imported documents are drafts. A knowledge manager
   must review and approve them in the new product before they ground answers.
7. **Cut over.** Point traffic at the new app. Keep the old app deployed and
   read-only.
8. **Rollback.** Keep the old app operational until acceptance gates pass. To
   roll back, restore the pre-cutover target backup and return traffic to the
   old app. Writes made in the new app after cutover are **not** replayed
   automatically; export them before rollback or reconcile manually. Never
   point the old app at the new database.

## Acceptance gates before cutover

- Dry-run and apply reports have no unexplained `conflicts` or `errors`.
- `drift` is empty and the legacy database stayed frozen.
- Every active legacy user has a mapping or an accepted conflict.
- Every organization has at least one owner (otherwise it is deactivated).
- Missing originals are listed and accepted for re-upload.
- A sample of documents is approved in the new app and retrieves correctly.
- Conversations and quality reports are present as archives and marked
  unverified.
- Backup restore has been rehearsed.

## Options

| Flag | Meaning |
| --- | --- |
| `--database ALIAS` | Legacy database alias |
| `--media-root PATH` | Legacy original files root |
| `--json PATH` | Write the full JSON report |
| `--apply` | Write to the new database (default: dry run) |
| `--dry-run` | Explicitly force a read-only rehearsal (overrides `--apply`) |
| `--limit N` | Max rows per legacy table (rehearsal) |
| `--batch-size N` | Rows fetched per page |
| `--no-copy-files` | Do not copy originals; mark for re-upload |
| `--no-verify-copies` | Skip post-copy hashing |
| `--no-enqueue` | Do not queue ingestion jobs |
| `--adopt-existing-users` | Link legacy users to existing accounts by email |
| `--require-email-verification` | Import active users unverified |
| `--baseline PATH` | Compare counts with an inventory report |
| `--strict` | Exit 2 on conflicts, errors or drift |

## Tests

The import has unit tests for its pure helpers and model constraints, a
fail-safe test for a missing legacy schema, and an end-to-end SQLite test that
seeds a synthetic legacy database, applies the import, verifies files, roles,
revisions, archives, queued jobs, and re-runs the command to prove idempotency.

```bash
cd backend
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b-test.sqlite3 DEBUG=True \
  python manage.py test migration_app \
  --settings=privai_django.settings_b2b
```

`settings_b2b` installs only the new apps. Run the whole new-product suite by
listing its apps explicitly; an unlabelled `manage.py test` also discovers the
legacy apps, whose URLs are not mounted in the B2B URLconf:

```bash
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b-test.sqlite3 DEBUG=True \
  python manage.py test \
  core_app knowledge_app support_app billing_app jobs_app migration_app \
  --settings=privai_django.settings_b2b
```

PostgreSQL-specific branches (read-only session enforcement,
`information_schema` discovery, `SKIP LOCKED` jobs) require a real PostgreSQL
test database; SQLite only exercises the portable code path.

## Known limitations

- One legacy source per target database is assumed for the document natural
  key (`organization`, `legacy_source_id`); the mapping table still records
  `source_alias`.
- S3-hosted legacy media is not read by this command; point `--media-root` at
  a local export or copy the objects first.
- Historical revisions without a stored original keep their text but no file.
- The ingestion worker that consumes the queued jobs is implemented in a
  later stage; until then jobs remain queued.
- Role mapping is documented above; review it with the customer before apply.
