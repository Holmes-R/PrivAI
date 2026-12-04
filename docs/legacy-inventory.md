# Legacy inventory and reconciliation tooling

The `inventory_legacy` command produces a **read-only** picture of the old
PrivAI database before any migration work. It never writes to the legacy
database and never prints private content.

```bash
cd backend
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b \
  python manage.py inventory_legacy --json /tmp/legacy-inventory.json
```

## What it reads

Static table map (`LEGACY_TABLES` in `backend/legacy_import/tables.py`):

| Logical name | Table |
| --- | --- |
| users | `auth_app_userprofile` |
| workspaces | `workspaces` |
| memberships | `workspace_memberships` |
| invitations | `workspace_invitations` |
| oidc_identities | `oidc_identities` |
| documents | `documents` |
| document_texts | `document_texts` |
| revision_work | `document_app_revisionwork` |
| search_passages | `document_app_searchpassage` |
| chat_history | `chat_history` |
| global_questions | `feedback_app_globalquestion` |
| quality_reports | `feedback_app_qualityreport` |

## Read-only guarantees

- Only `SELECT` statements are issued.
- On PostgreSQL the session is switched to
  `SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY` for the duration and
  restored afterwards; the report records `read_only_enforced`.
- Table identifiers come from a static allow-list, never from user input.
- The report contains counts, status distributions, record **ids**, and
  presence/hash-match results. It contains no emails, titles, document text,
  or file hashes.

## Options

| Flag | Meaning |
| --- | --- |
| `--database ALIAS` | Alias holding legacy tables (default `LEGACY_DATABASE_ALIAS`) |
| `--media-root PATH` | Root of legacy original files (default `LEGACY_MEDIA_ROOT`) |
| `--json PATH` | Write the full JSON report |
| `--max-files N` | Verify at most N originals (default 500, `0` = all) |
| `--no-verify-files` | Skip original-file checks |
| `--scan-orphan-files` | Walk the media root and count unreferenced files |
| `--baseline PATH` | Compare counts against a previous report (drift) |
| `--strict` | Exit `2` when anomalies are present |

## Report shape

```json
{
  "generated_at": "...",
  "database_alias": "default",
  "vendor": "postgresql",
  "read_only_enforced": true,
  "tables": {"present": ["users", "..."], "missing": []},
  "counts": {"users": 12, "documents": 340, "...": 0},
  "distributions": {
    "documents_by_status": {"ready": 300, "failed": 4},
    "documents_never_published": 3,
    "documents_pending_replacement": 1,
    "memberships_by_role": {"owner": 5, "editor": 9, "viewer": 40},
    "invitations_open": 2,
    "invitations_expired_open": 0,
    "quality_reports_unresolved": 7
  },
  "integrity": {
    "documents_without_workspace": 0,
    "documents_without_user": 0,
    "documents_without_file": 2,
    "memberships_without_user": 0
  },
  "files": {
    "checked": 338, "present": 336, "missing": 2,
    "hash_match": 334, "hash_mismatch": 2,
    "outside_media_root": 0, "unreadable": 0,
    "missing_sample": ["1201"], "mismatch_sample": ["1302"],
    "truncated": false
  },
  "warnings": [],
  "errors": [],
  "strict_failure": false
}
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Inventory completed |
| 1 | Configuration/database error, or a required table is missing |
| 2 | `--strict` and anomalies (missing files, hash mismatch, required table) |

A JSON report is written **before** the error is raised, so a failed run still
leaves an artefact for diagnosis.

## Separate legacy database

If the legacy data lives in a different database, point the tool at it:

```bash
export LEGACY_DATABASE_URL=postgresql://user:pass@host:5432/privai_legacy
export LEGACY_MEDIA_ROOT=/srv/privai-legacy/media
```

`settings_b2b` then exposes it as the `legacy` alias and sets
`LEGACY_DATABASE_ALIAS=legacy`.

## File verification

For each document with a stored path the tool resolves it under the media root
(refusing traversal outside it), checks existence, and recomputes SHA-256 to
compare with the stored `content_hash`. S3-backed legacy media is **not**
verified by this command; it reports what the local filesystem shows. Missing
originals are expected to become `requires_reupload` records during migration.

## Known gaps

- Reverse orphan scan is opt-in and walks the filesystem; it is not bounded by
  `--max-files`.
- Only filesystem media is hashed; S3 objects need a separate verifier.
- Reconciliation currently compares counts and file status; per-record
  identity mapping is produced by `migrate_legacy` (see
  `docs/legacy-migration.md`).
