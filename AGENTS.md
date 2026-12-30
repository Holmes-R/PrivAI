# PrivAI coding context

**Maintenance:** Update this file whenever architecture, dependencies, commands, or coding conventions change. Keep it under 250 lines; verify claims against source and put unresolved details in section 6.

## 1. Project Overview & Tech Stack
    
- Self-hosted document RAG: upload PDF/DOCX/TXT, retrieve passages, generate answers/summaries/questions, retain private document chats, and share documents through workspaces.
- Optional company OpenID Connect sign-in and import of one configured SharePoint library.
- Source/configuration take precedence over outdated README descriptions. This guide records source inspection, not a successful deployment or test run.

| Layer | Evidence-backed stack |
| --- | --- |
| Runtime | Python 3.11 (`.python-version`, Dockerfile, CI) |
| Web/API | Django 5.2.19, DRF 3.15.2, Gunicorn 23.0.0, WhiteNoise 6.9.0 |
| Authentication | Django sessions, SimpleJWT 5.5.1, DRF token authentication; Authlib 1.6.12 for OIDC |
| SQL | SQLite by default; PostgreSQL via `DATABASE_URL` and psycopg |
| Retrieval | ChromaDB 1.5.9; local Sentence Transformers 3.4.1, `all-MiniLM-L6-v2` on CPU |
| Generation | Local Transformers/PyTorch seq2seq model, default `google/flan-t5-small`; optional Gemini REST calls through `requests` |
| Background work | Celery 5.6.0, Redis broker, SQL-backed work journal |
| Extraction | pdfplumber/pdfminer.six; python-docx |
| Original files | Django filesystem storage or django-storages S3 backend |
| Browser | Django templates, custom CSS/JavaScript; older templates use vendored Bootstrap and markdown-it |
| Verification | Python 3.11; Django test runner, Ruff 0.14.6, Playwright 1.56.0; Node 20 frontend with ESLint 9 flat config, TypeScript, Vite |
| Alternative engine | `backend/vector_engine/`: FastAPI/Uvicorn, python-jose, Google GenAI SDK; not launched by current deployment files |

- Dependencies: `requirements.txt` pins runtime (including `drf-spectacular`, `psycopg[binary]`); `requirements-test.txt` explicitly pins CI/test packages (including B2B/API/PostgreSQL) and omits neural model runtimes; `requirements-dev.txt` aligns shared Ruff/Playwright pins and Django stubs.
- `openai` is used by the B2B embeddings and support-draft providers. Legacy Gemini generation calls REST through `requests` rather than the installed Google SDK.

### B2B SaaS product (in progress)

- Runs beside the legacy app on `privai_django/settings_b2b.py` (entry point `backend/manage_b2b.py`); `AUTH_USER_MODEL = 'core_app.User'`; legacy apps and their migrations are excluded there.
- New apps: `core_app` (identity, organizations, memberships), `knowledge_app`, `support_app`, `billing_app`, `jobs_app`, `migration_app`. Legacy apps remain on `privai_django.settings` and `privai_django/urls.py`.
- The new product uses a PostgreSQL-backed job queue and OpenAI providers; Celery, Redis, ChromaDB, and local model runtimes are legacy-only. `privai_django/__init__.py` imports Celery lazily so B2B settings load without Celery installed.
- B2B runtime deps in `requirements.txt` / `requirements-test.txt`: `django-cors-headers`, `argon2-cffi`, `stripe`, `drf-spectacular`, `psycopg[binary]`. `requirements.lock` records the B2B snapshot; shared pins match `requirements.txt`.
- Migration tooling lives in `migration_app` and `legacy_import`; see
  `docs/legacy-inventory.md` and `docs/legacy-migration.md`.

## 2. Commands

### Setup and local services

- Run from repository root unless stated otherwise; activate the virtual environment in each terminal.
- Fresh setup only: copy `.env.example` to `.env`; do not overwrite existing private configuration.
- Settings load root `.env`. For local HTTP use `DEBUG=True`; production requires a stable `DJANGO_SECRET_KEY` of at least 32 characters.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
# For lint/tests, also install:
python -m pip install -r requirements-test.txt
```

| Task | Command | Directory / prerequisite |
| --- | --- | --- |
| Migrate | `python backend/manage.py migrate --noinput` | Root; selected database |
| Development web | `DEBUG=True python backend/manage.py runserver` | Root; port 8000 |
| Vector server | `chroma run --host 127.0.0.1 --port 8001 --path backend/chroma_db` | Root; set `CHROMA_PORT=8001` for all Django processes to avoid the web port |
| Broker | `docker compose up -d broker` | Root; Compose requires `.env` and nonempty URL-safe `POSTGRES_PASSWORD` |
| Ingestion worker | `celery -A privai_django worker --concurrency=1 --loglevel=WARNING` | `backend/`; broker, Chroma, shared SQL/media |
| Recovery dispatcher | `python backend/manage.py recover_documents --watch` | Root; continuously republishes SQL work |
| Optional SharePoint sync | `python backend/manage.py sync_sharepoint --watch` | Root; configured tenant/library/credentials |
| Collect static assets | `DEBUG=True python backend/manage.py collectstatic --noinput` | Root; also runs during Docker build |
| Production web | `gunicorn --chdir backend privai_django.wsgi:application --bind 0.0.0.0:8000 --workers 1 --threads 2 --timeout 600` | Root; production configuration |
| Build images | `docker compose build` | Root; Compose environment configured |
| Run complete stack | `docker compose up --build -d` | Root; legacy services on 8000 plus B2B release/web:8001/workers/dispatcher_b2b |
| Enable connector service | `docker compose --profile sharepoint up -d` | Root; SharePoint configuration required |
| Readiness | `curl --fail http://localhost:8000/ready/` | Running web; checks SQL work schema and configured Chroma heartbeat |

- Compose runs legacy migrations through one-shot `release` and B2B migrations (after `ensure_b2b_database`) through `release_b2b`; entrypoint only executes its command. B2B health checks cover web `/ready/` and worker/dispatcher heartbeat file; `dispatcher_b2b` supervises recovery scans. See `docs/b2b-deployment.md`.
- Provision local generation weights/tokenizer before use; `local_files_only=True` prevents automatic generation-model downloads. Embedding-model initialization may download its model; web and ingestion workers need compatible configuration. See README, “Verify generation.”

### CI checks and tests

- `.github/workflows/verify.yml` runs on Python 3.11 with a PostgreSQL 16 + pgvector service, installs `requirements-test.txt` (including `drf-spectacular` and `psycopg[binary]`), verifies `pip check`, and runs legacy and B2B Django check, migration-drift, and test commands as separate steps. `.github/workflows/frontend.yml` runs on Node 20 with `npm ci`, lint, type-check, and build.
- Use isolated test configuration: `.env`/environment can otherwise select external SQL or services. Tests and benchmarks can write data/files.

```bash
# From backend/
ruff check .
# Legacy
DEBUG=True python manage.py check
DEBUG=True python manage.py makemigrations --check --dry-run
python manage.py test privai_django auth_app document_app feedback_app frontend_app --exclude-tag=integration --exclude-tag=browser
python manage.py test document_app --tag=integration
python -m playwright install --with-deps chromium --only-shell
python manage.py test frontend_app --tag=browser
# B2B
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b DEBUG=True python manage.py check
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b DEBUG=True python manage.py makemigrations --check --dry-run
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b DEBUG=True python manage.py test core_app knowledge_app support_app billing_app jobs_app migration_app --exclude-tag=browser
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b DEBUG=True python manage.py test core_app.test_browser --tag=browser
# From frontend/ (Node 20)
npm ci
npm run lint
npm run type-check
npm run build
```

| Additional task | Command from `backend/` |
| --- | --- |
| Focused lifecycle tests | `python manage.py test document_app.test_lifecycle document_app.test_worker` |
| SharePoint tests | `python manage.py test document_app.test_sharepoint` |
| Verify local provider | `python manage.py verify_generation --mode local` |
| Verify cloud provider | `python manage.py verify_generation --mode cloud` |
| Synthetic retrieval evaluation | `python manage.py evaluate_retrieval` |
| Hybrid evaluation | `python manage.py evaluate_hybrid --repetitions 20` |
| Mixed workload benchmark | `python manage.py benchmark_hybrid_mixed --iterations 10` |
| Reindex inventory | `python manage.py reindex_documents --dry-run` |
| Reindex older chunk formats | `python manage.py reindex_documents --limit 100` |
| SQL lexical backfill | `python manage.py backfill_search_passages` |
| Metrics snapshot | `python manage.py document_metrics` |

- Hybrid evaluation/benchmark and lexical backfill require PostgreSQL; use disposable databases. Cloud verification requires `ALLOW_CLOUD_GENERATION=True`, `GEMINI_MODEL`, and `GEMINI_API_KEY`.
- No Python formatter command or repository-wide formatting policy is configured; CI invokes Ruff lint plus frontend ESLint, `tsc`, and Vite build.

### B2B product commands (run from `backend/`)

```bash
export DJANGO_SETTINGS_MODULE=privai_django.settings_b2b
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b.sqlite3 DEBUG=True python manage.py check
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b.sqlite3 DEBUG=True python manage.py migrate
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b-test.sqlite3 DEBUG=True \
  python manage.py test core_app knowledge_app support_app billing_app jobs_app migration_app
python manage.py inventory_legacy --json /tmp/legacy-inventory.json
python manage.py migrate_legacy --json /tmp/migration-dry-run.json   # add --apply to write
# Stage 4 ingestion workers and repair commands:
python manage.py run_worker --queues=ingestion   # run a separate cleanup worker too
python manage.py recover_b2b --watch             # supervise jobs/drafts/quotas recovery
python manage.py ensure_b2b_database             # create configured PG database if absent
python manage.py reindex_knowledge --dry-run     # rebuild embeddings from originals
python manage.py recover_drafts                  # settle crashed draft generations
```

- Unlabelled test discovery crosses app families: legacy settings fail to import B2B test models, while legacy app tests 404 under the B2B URLconf. List legacy apps for legacy tests and B2B apps for B2B tests. CI provisions PostgreSQL 16 + pgvector and sets `DATABASE_URL`; the end-to-end migration test also seeds a synthetic legacy schema locally.
- Stages 4–6 are documented in `docs/stage-4-ingestion.md`, `docs/stage-5-retrieval.md` and `docs/stage-6-drafting.md`; tests live in `knowledge_app.test_ingestion`, `jobs_app.tests`, `knowledge_app.test_retrieval` and `support_app.tests`.

## 3. Architecture & Directory Structure

- Active request path: browser/API → Django URLs/middleware → DRF views/serializers → access checks → SQL/retrieval/generation.
- Ingestion: SQL transaction records document intent + input bytes → after-commit Redis message containing work ID → Celery → extraction/chunking/embedding → Chroma + SQL passages → publication of active revision.
- SQL is authoritative for access, revisions, and job state; Redis transports jobs. Dispatcher scans SQL every five seconds for recoverable work.
- Generation runs in the web process's thread pool, not Celery. SharePoint sync is a separate polling management process.
- B2B ingestion: SQL records the immutable revision → `jobs_app` job (PostgreSQL `SKIP LOCKED`, lease, bounded retries) → bounded extraction subprocess → deterministic chunking → OpenAI/hashing embeddings → short publish transaction. Manual articles process synchronously; binaries through `run_worker`.
- Deployment definitions: `Dockerfile`, `docker-compose.yml`, `Procfile`, `render.yaml`. Compose supports legacy and B2B on separate `privai`/`privai_b2b` databases with shared media volume; Render and Procfile are legacy-only. Details, upgrade, health checks, recovery and rollback commands: `docs/b2b-deployment.md`.

```text
PrivAI/
├── AGENTS.md / README.md / requirements*.txt / ruff.toml / .env.example
├── Dockerfile / docker-compose.yml / docker-entrypoint.sh / Procfile / render.yaml
├── .github/workflows/             # CI commands
├── docs/                         # SharePoint, retrieval, hybrid search, performance
└── backend/
    ├── manage.py                 # Django management entry point (legacy settings)
    ├── manage_b2b.py             # entry point for privai_django.settings_b2b
    ├── privai_django/            # settings/config, root URLs, WSGI/ASGI, Celery
    ├── core_app/                 # B2B identity, organizations, memberships, errors
    ├── knowledge_app/            # B2B catalog, documents, revisions, eligibility
    ├── support_app/              # B2B support cases, drafts, feedback, impact
    ├── billing_app/              # B2B plans, usage, quotas, Stripe state
    ├── jobs_app/                 # B2B PostgreSQL-backed durable jobs
    ├── migration_app/            # legacy import bookkeeping and archives
    ├── legacy_import/            # shared legacy table map and file helpers
    ├── auth_app/                 # users, workspace roles/invitations, OIDC
    ├── document_app/
    │   ├── models.py / views.py / serializers.py / urls.py
    │   ├── access.py / lifecycle.py / tasks.py / signals.py
    │   ├── uploads.py / chunking.py / vector_store.py
    │   ├── retrieval.py / lexical.py / rag.py / generation.py / citations.py
    │   ├── text_cache.py / generation_cache.py / queries.py / state.py
    │   ├── sharepoint.py / sharepoint_graph.py / metrics.py / middleware.py
    │   ├── management/commands/  # recovery, rebuild, reindex, evaluation
    │   └── evaluation/          # synthetic corpus, hashing embedder, memory store
    ├── feedback_app/            # private history, global question references, reports
    ├── frontend_app/            # template selection; browser test
    ├── templates/               # active saas_* pages and older template family
    ├── static/                  # CSS, JS, vendored browser libraries
    └── vector_engine/app/       # alternative FastAPI implementation
```

## 4. Important Modules & Implementation Details

| Area | Critical implementation / invariant |
| --- | --- |
| Startup | `manage.py`, `privai_django/wsgi.py`; `settings.py` uses `config.py` environment validation; `privai_django/celery.py` autodiscovers tasks |
| Authentication | `auth_app/views.py`: session login/register/logout and JWT login/register; browser CSRF token comes from page metadata via `static/js/api.js` |
| Workspace permissions | `auth_app/workspaces.py`: viewer reads/asks; editor mutates documents; owner manages membership/policy; preserve at least one owner |
| Document authorization | `document_app/access.py`: use `accessible_documents()`/`active_documents()` rather than uploader-only filtering; recheck access/revisions before returning generated/cached content |
| SharePoint access | Workspace membership + verified tenant Entra ID + fresh direct-user grant + matching active/local revision; imported documents are read-only to normal API mutations |
| Cloud policy | Explicit cloud mode AND deployment flag AND every contributing workspace's policy; team creation disables cloud; personal workspaces default to allowed subject to deployment policy |
| Submission | `lifecycle.submit()`: workspace destination is fixed; hash/file-type equality reuses intended revision; `transaction.on_commit()` dispatch avoids publishing uncommitted work |
| Publication | `revision` is intended; `active_revision` is readable. Failed/in-progress replacements keep the previous original/text/vectors readable |
| Worker ownership | `tasks.execute()`: UUID claim token, 120-second lease, max three attempts; deterministic IDs support replay; guards prevent superseded publication |
| Cleanup | `signals.py` registers post-delete cleanup. `RevisionWork` stores integer parent IDs without FKs so cleanup survives document/user deletion |
| Extraction/chunking | `uploads.py`: bounded validation and structured extraction; `chunking.py`: title-aware token budget, overlap, page/section/table metadata, revision-scoped IDs; format version 2 |
| Vector storage | `vector_store.py`: lazy model/client; collection `user_<uploader_id>`; shared-workspace retrieval groups accessible documents by uploader |
| Retrieval | `retrieval.py`: active-revision filters, collection-specific cosine/L2 metric, score floor/margin, overlap deduplication; shared by search/Q&A/evaluation |
| Lexical/hybrid | `lexical.py`: PostgreSQL full-text search/exact identifiers; hybrid reciprocal rank fusion `1/(60+rank)`; GIN indexes in migration 0009 |
| Prompt construction | `rag.py`: retrieved excerpts and compact citations; only server-loaded latest three document/user turns; ignores client history |
| Generation | `generation.py`: local default, no automatic cloud fallback; 30-second deadline, two outstanding tasks, serialized local inference; Gemini retries transient errors at most once |
| Citations | `citations.py`: validates source-number bounds, not factual entailment; invalid references are reported in metadata rather than rejecting the answer |
| Performance | `queries.with_job_state()` avoids per-document Chroma calls; stable `-created_at,-pk` pagination, default 20/max 100; revision-keyed text and generation caches |
| Persistence | `DocumentText` stores extracted text; `SearchPassage` stores lexical passages; successful per-document answers create `ChatHistory`; `GlobalQuestion` stores question/source IDs, not answer text |
| Reports | `feedback_app`: reports reference exactly one chat/global question; uploader/current workspace owners can review accessible document reports |
| Connector | `sharepoint.py`: replayable delta pages, eTag checks, claim guards, expiring permission snapshots; `sharepoint_graph.py` restricts drive/HTTPS download host and redirects |
| Metrics | Non-identifying labels; API/provider counters are process-local, queue gauges come from SQL; `document_metrics` does not aggregate other processes' memory |
| B2B jobs | `jobs_app/queue.py`: UUID claim token, lease/heartbeat, `SKIP LOCKED` on PostgreSQL, SQLite CAS fallback, backoff and expired-lease recovery; partition with `run_worker --queues=ingestion,cleanup` |
| B2B ingestion | `knowledge_app/ingestion/`: magic-byte validation, bounded subprocess extraction (`PDF_EXTRACTOR=auto|docling|pdfplumber`), token chunks with offsets/pages/sections, batched embeddings; publish only a `ready` revision and never roll back the active one on replacement failure |
| B2B retrieval | `knowledge_app/retrieval.py`: shared hybrid search over active ready revisions using `eligible_documents()`; exact identifier + PostgreSQL full-text + exact pgvector cosine, fused with RRF `1/(60+rank)`, deduped and bounded; diagnostics manager-only |
| B2B drafting | `support_app/generation.py`: separate customer-reply/internal-note calls, customer-visible evidence/history isolation, persisted evidence snapshot/tokens/outcome, citation validation, independent lexical claim support, source-change warnings, idempotency keys and `recover_drafts` |

- API roots: `/auth/`, `/api/documents/`, `/api/history/`; root URLconf also provides `/admin/`, `/ready/`, and authenticated `/media/<path>`.
- Document routes: collection/detail CRUD, `ask/`, `search/`, `suggest-global/`, `<id>/preview/`, `<id>/source/<chunk>/`, `<id>/summarize/`, `<id>/suggest/`, `<id>/jobs/<revision>/` (GET status/POST retry).
- Sessions use HttpOnly cookies and CSRF; JWT clients use Bearer access tokens. Session logout does not revoke JWTs; lifetimes are one day/seven days for access/refresh.
- Default DRF permission is `IsAuthenticated`; public account routes explicitly opt out. Workspace management is a session-backed HTML form endpoint, not a JSON workspace API.
- `SEARCH_MODE=vector` is default; lexical/hybrid fail startup on SQLite. Backfill existing passages before enabling lexical/hybrid.
- Web/worker must share SQL, original-file storage, Chroma, and compatible embeddings. Do not open one embedded Chroma directory from multiple processes; use the HTTP service.
- Upload limits default to 10 MiB, 200 PDF pages, 40 MiB expanded DOCX. Upload acknowledgment precedes deep parsing/indexing; inspect job/state fields for completion.
- `RevisionWork.payload` can retain private bytes on pending/failed work. Back up SQL, media, and Chroma consistently; external storage/vector writes are not rolled back by SQL transactions.
- Native generation work may finish after a response timeout and continues occupying its slot. Summary/suggestion text preparation occurs before entry into the bounded generation executor.
- `frontend_app/views.py` currently serves `saas_*` templates. Older `documents.html`/`document_ask.html`/`ask.html` use richer shared helpers; editing those alone does not change active document pages.
- `RAG_URL` is configured but unused by Django. `sync_google.py` is empty; model choices for Google Docs/Notion do not establish working connectors.

## 5. Coding Conventions

- Python: four-space indentation, snake_case functions/modules, PascalCase classes, uppercase constants; quote style/type annotations vary. Follow nearby code rather than imposing an unconfigured formatter.
- Django patterns: thin URL declarations; DRF generic/decorated views and serializers; explicit shared lifecycle/access helpers; ORM querysets, constraints, atomic transactions, and locks for state transitions.
- Model changes use committed numbered Django migrations; run migration-drift checks. Preserve revision-zero metadata compatibility (`document_id`) alongside modern `doc_id`/`revision_key` records.
- Validation uses DRF serializers or Django `ValidationError`; `InvalidUpload` exposes fixed safe messages. Provider/connector exceptions must not expose credentials, signed URLs, prompts, or parser diagnostics.
- Generation outcomes: `no_evidence` 422, `policy_denied` 403, `provider_unavailable` 503, `timeout` 504; source/access changes can return 409; inaccessible resources use 404.
- Browser writes use same-origin cookies and `X-CSRFToken`; multipart bodies use `FormData`. Shared helpers build text nodes/approved Markdown elements; active SaaS templates also contain `innerHTML` (see section 6).
- Tests use Django/DRF `TestCase`, `SimpleTestCase`, and transactional API fixtures; mocks/`override_settings`/temporary media isolate providers and storage.
- `document_app/test_support.py` supplies two-user fixtures, fake embeddings/generation, and synchronous patched Celery dispatch. Check access isolation, revision races, retries, and failure outcomes when changing those paths.
- Integration tests use temporary real Chroma; browser tests use Playwright. PostgreSQL lexical tests skip on SQLite. Synthetic evaluation uses a hashing embedder/mocked answers, not production model quality.
- Ruff targets Python 3.11 and excludes `backend/vector_engine`; do not describe that engine as CI-linted.
- Keep `.env`, credentials, private document content, and model/provider responses out of source and identifying logs; use `.env.example` for configuration examples.

## 6. Open Questions / Unverified

- Which legacy frontend is intended? Active SaaS pages omit older cloud/workspace/citation/retry controls; `frontend_app/test_browser.py` expects older selectors such as “Upload New” and `#uploadSubmitBtn`; the local browser-suite outcome is unverified.
- Email ownership: registration/profile edits do not verify mailboxes, while invitation acceptance checks account email plus invitation secret. Required identity assurance needs clarification.
- Is the alternative FastAPI engine still supported? Deployment files do not launch it, and its access/provider behavior differs from Django; do not assume equivalent security semantics.
- Local model provisioning/persistence, real provider availability, and production capacity have not been verified. Docker build does not provision generation weights.
- CI provisions PostgreSQL 16 with pgvector (`pgvector/pgvector:pg16`) and sets `DATABASE_URL` for Django verification; SQLite remains the local default. Published synthetic benchmark numbers are not production neural-model/service measurements.
- Actual OIDC/SharePoint tenant behavior, provider permission visibility, and ACL refresh capacity on large libraries require tenant acceptance tests; existing connector tests mock Graph.
- `Workspace.owner` controls cascade ownership while memberships control management roles; intended account deletion/ownership-transfer semantics need clarification. No shared Django cache or formatter is configured; multi-process throttle/cache policy and preferred formatting remain unspecified.
- Legacy checks, migration drift, 90 unit tests (3 skipped), 5 integration tests, and B2B checks, migration drift, and 228 app tests (2 PostgreSQL-only concurrency tests skipped on SQLite) pass locally with SQLite. The quota concurrency tests also pass against a disposable PostgreSQL 16 + pgvector container. OpenAI/Docling, Stripe, email delivery, and S3 remain unverified locally.
- Disposable Compose clean-install and existing-volume upgrade checks also passed (separate DBs, pgvector, migrations, frontend, worker lease recovery, cleanup, media persistence). The React app under `frontend/` is implemented and tested; upload and case/draft UI live in `KnowledgePage.tsx` and `CasesPage.tsx` (see `docs/frontend-v2.md`). Frontend lint, type-check, and build pass with Node 20.
- The B2B initial migrations were edited to shorten index names to 30 characters (Django `models.E034`); they are not immutable released migrations, so reset disposable B2B databases when changing them.
