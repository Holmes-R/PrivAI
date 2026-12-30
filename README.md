# PrivAI — Private Document RAG

> **Live Link:** [https://privai-qt3n.onrender.com/](https://privai-qt3n.onrender.com/)

A privacy-first Retrieval-Augmented Generation (RAG) system that lets you upload documents (PDF, DOCX, TXT) and ask questions about them using AI — **your data stays under your control**.

---
### Situation
Users needed a way to extract insights from their private documents without sending sensitive data to public AI services like ChatGPT or NotebookLM. Existing solutions either required uploading data to third-party servers or lacked per-document Q&A with persistent chat history.

### Task
Build a self-hosted document Q&A platform where users can upload documents, get AI-generated answers grounded in their content, and maintain a searchable history — with the entire pipeline running on their own infrastructure.

### Action
- Built a **Django + DRF** backend with JWT-based authentication and per-user ChromaDB vector stores
- Run generation locally by default, with optional, explicitly selected Gemini generation
- Added **sentence-transformers** (`all-MiniLM-L6-v2`) for local embedding generation, keeping all vector data in a local ChromaDB instance
- Designed a **glassmorphism UI** with per-document Ask pages, cross-document search, suggested questions, document preview with AI summarization, and chat export
- Implemented **file signature validation** (magic bytes) on both frontend and backend to reject non-document files (images, binaries)
- Deployed on **Render** using Gunicorn with memory-optimized settings

### Result
A fully functional private RAG system deployed and accessible online. Users can upload documents, receive AI-synthesized answers with inline source citations, view chat history per document, and export Q&A conversations — all while keeping embeddings and data on their own instance.

---

## Features

### 📄 Document Management
- Upload PDF, DOCX, and TXT files
- Preview document content with word count and chunk status
- AI-generated document summaries (one-click)
- Delete documents with automatic vector cleanup
- File signature validation — rejects images/binary files at upload time

### 🔍 Cross-Document Q&A
- Ask questions across all your documents at once
- AI suggests 6 contextual questions based on your uploaded content
- Answers synthesized from multiple sources with inline citations (`[Source 1]`, `[Source 2]`)
- Markdown-formatted responses with headings, lists, and bold terms

### 📑 Per-Document Chat
- Dedicated Ask page for each document
- Persistent chat history per user per document
- Follow-up question context (last 3 Q&As included automatically)
- Export chat history as Markdown file

### 🔐 Authentication & Security
- HttpOnly browser sessions and JWT access/refresh tokens for API clients
- Per-user vector collections — no data leakage between users
- All embeddings stored locally in ChromaDB
- Session-free API design (no cookies, no CSRF)

### 🎨 UI/UX
- Glassmorphism design with gradient backgrounds
- Responsive card layout for documents
- Loading states, fade-in animations, smooth transitions
- Light theme (dark mode removed on request)

### 🛡️ Error Resilience
- A 30-second generation deadline covers document preparation, retrieval, and provider calls
- Transient Gemini failures get at most one retry within the same deadline
- Binary/garbage chunk detection — corrupt chunks filtered before reaching the LLM

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Django 5.1, Django REST Framework |
| Auth | Django sessions (browser), SimpleJWT (API clients) |
| Vector DB | ChromaDB (persistent, per-user collections) |
| Embeddings | sentence-transformers (all-MiniLM-L6-v2) |
| Generation | Local Hugging Face seq2seq model or deployment-configured Gemini model |
| Frontend | Django Templates, Bootstrap 5, marked.js |
| Deployment | Render (Gunicorn) |

---

## Quick Start

```bash
# Clone
git clone https://github.com/Holmes-R/PrivAI.git
cd PrivAI

# Set up venv
python -m venv venv
venv\Scripts\activate    # Windows
# source venv/bin/activate  # Linux/Mac

# Install
pip install -r requirements.txt

# Environment
cp .env.example .env
# Provision the local generation model (below). For production set a strong DJANGO_SECRET_KEY:
# python -c "import secrets; print(secrets.token_urlsafe(50))"

# Run
python backend/manage.py migrate
python backend/manage.py runserver
# In separate terminals, start Redis, the Chroma service, and then:
# cd backend && celery -A privai_django worker --concurrency=1 --loglevel=WARNING
# python backend/manage.py recover_documents --watch
```

> **Note:** First start takes ~30s due to sentence-transformers model download.

---

## Verify generation

Provision local model weights and tokenizer files before starting workers.
For the default model, run the following with the production requirements
installed and a writable persistent model directory:

```sh
python -c "from huggingface_hub import snapshot_download; snapshot_download('google/flan-t5-small', local_dir='/models/flan-t5-small', allow_patterns=['*.json','*.model','model.safetensors','pytorch_model.bin'])"
export LOCAL_GENERATION_MODEL=/models/flan-t5-small
python backend/manage.py verify_generation --mode local
```

Each worker loads the local model once from disk. For cloud verification, set
`ALLOW_CLOUD_GENERATION=True`, configure the deployment's `GEMINI_MODEL` and
supply `GEMINI_API_KEY` through its secret environment. Restart workers, then
run `python backend/manage.py verify_generation --mode cloud` in that environment.
The command uses a fixed synthetic sample, prints the outcome, and exits nonzero
on failure. Choose a model that supports generateContent for the configured
project. [Gemini API reference](https://ai.google.dev/api/generate-content)

All generation endpoints accept POST with `mode` set to `local` (default) or
`cloud`. Q&A accepts a nonblank question up to 2,000 characters, 1–10 results
(default 5), and an optional owned document ID. Django loads the latest three
turns for that document and user. Client-supplied history is ignored. Successful
responses include `outcome: success`, the effective mode, and the action's
answer/sources, summary, or questions. Errors include an outcome and detail:
`no_evidence` (422), `policy_denied` (403), `provider_unavailable` (503), and
`timeout` (504). Invalid parameters return 400 and inaccessible documents 404.
Only successful document Q&A appends history. Workers allow two outstanding
generation tasks; a busy worker returns 503. A timed-out native operation may
finish in its occupied slot after the caller receives 504.

## Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `ALLOW_CLOUD_GENERATION` | No | False | Permit users to select Gemini for an action |
| `GEMINI_MODEL` | For cloud | — | Exact model ID available to the deployment (without the models/ prefix) |
| `GEMINI_API_KEY` | For cloud | — | Gemini API credential |
| `LOCAL_GENERATION_MODEL` | For local | google/flan-t5-small | Cached seq2seq model ID or directory readable by each worker |
| `DJANGO_SECRET_KEY` | Yes in production | generated in DEBUG/tests | Django/JWT signing secret; must be at least 32 characters |
| `DEBUG` | No | `False` | Debug mode; set `True` for local development |
| `ALLOWED_HOSTS` | No | `localhost,127.0.0.1,.onrender.com` | Comma-separated allowed hosts |
| `CSRF_TRUSTED_ORIGINS` | No | localhost + `*.onrender.com` | Comma-separated trusted origins |
| `DATABASE_URL` | No | — | `postgresql://...` URL; overrides SQLite |
| `SQLITE_PATH` | No | `backend/db.sqlite3` | SQLite file path |
| `SECURE_SSL_REDIRECT` | No | `True` when `DEBUG=False` | Redirect HTTP to HTTPS |
| `SECURE_HSTS_SECONDS` | No | `31536000` when `DEBUG=False` | HSTS max-age |
| `SECURE_HSTS_INCLUDE_SUBDOMAINS` | No | `True` when `DEBUG=False` | Include subdomains in HSTS |
| `SECURE_HSTS_PRELOAD` | No | `False` | Enable HSTS preload |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | No | `True` when `DEBUG=False` | Secure cookie flags |

Copy `.env.example` to `.env` and fill in the values. Never commit `.env` or a real secret. In production, `DEBUG=False` without a strong `DJANGO_SECRET_KEY` fails at startup by design.

---

## Project Structure

```
backend/
├── document_app/        # Document CRUD, RAG, vector store
│   ├── rag.py           # Retrieval and generation inputs
│   ├── generation.py    # Policy, deadline and provider adapters
│   ├── vector_store.py  # ChromaDB client, embeddings
│   ├── signals.py       # Auto-index documents on upload
│   └── utils.py         # Text extraction & chunking
├── feedback_app/        # ChatHistory model & API
├── frontend_app/        # Template rendering views
├── auth_app/            # Custom user model & JWT auth
├── privai_django/       # Django settings & URLs
├── templates/           # HTML templates
├── static/              # CSS, JS
└── requirements.txt
```

---

## Browser and API authentication

The browser posts to `/auth/session/login/`, `/auth/session/register/`, and
`/auth/session/logout/`. Same-origin writes send the masked token rendered in
the page as `X-CSRFToken`, including multipart uploads. After deployment,
existing browser users sign in once to establish a session. Both login
endpoints share a limit of 10 requests per minute per peer IP in Django's
cache. With the default local-memory cache each worker has its own limit,
and clients behind the same reverse proxy can share a bucket.

API clients continue to use the JWT routes below and send
`Authorization: Bearer <access token>`. Serve private `/media/` requests
through Django so its owner check and attachment headers apply.

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| POST | `/auth/register/` | Register |
| POST | `/auth/login/` | Login |
| GET | `/api/documents/` | List documents |
| POST | `/api/documents/` | Upload document |
| GET | `/api/documents/<id>/preview/` | Preview document |
| POST | `/api/documents/<id>/summarize/` | AI summary |
| POST | `/api/documents/<id>/suggest/` | Per-doc question suggestions |
| POST | `/api/documents/ask/` | Ask question (cross-doc or per-doc) |
| POST | `/api/documents/suggest-global/` | Cross-doc question suggestions |
| POST | `/api/documents/search/` | Semantic search |
| DELETE | `/api/documents/<id>/` | Delete document |
| GET | `/api/history/chat/` | Chat history |

---

## Verification

Use Python 3.11, as in the Docker image. From a clean checkout, create a
virtual environment at the repository root and run Django from `backend/`
so its test runner discovers all application tests.

```sh
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
cd backend
ruff check .
DEBUG=True python manage.py check
DEBUG=True python manage.py makemigrations --check --dry-run
python manage.py test --exclude-tag=integration --exclude-tag=browser
python manage.py test --tag=integration
python -m playwright install --with-deps chromium --only-shell
python manage.py test --tag=browser
```

The test requirements use the production dependency pins and omit model
runtimes. The suite needs no provider credentials or downloaded models.
Use the default SQLite configuration in a clean environment. Django creates
a test database, uploaded files use temporary media storage, and the
integration test creates and closes a temporary persistent Chroma client.
It exercises upload, indexing, retrieval, and history for two owners whose
documents have the same title.

Before the upgrade, `python manage.py test` from `backend/` passed all 19
tests on Django 5.1.4 and Python 3.11. The verification workflow runs the
commands above on pushes and pull requests.

## Document revisions and recovery

Django records the intended revision and SHA-256 of an accepted upload before
indexing. A durable work row holds its input until publication. The upload
process publishes its SQL work ID to Redis after commit. A Celery worker performs ingestion. During a replacement, the file,
preview, download and search results continue to use the last published revision.
The document API exposes `revision`, `active_revision`, `ingestion_status`,
`chunk_count`, `content_hash` and `failure_reason`. A failed first upload has
no active revision. Repeating a file-only PATCH with identical bytes and type
reuses its revision. Only a successful publication changes the active pointer.

Set `DOCUMENT_MAX_BYTES` (default 10 MiB), `DOCUMENT_MAX_PDF_PAGES` (200)
and `DOCUMENT_MAX_DOCX_BYTES` (40 MiB uncompressed). File-only PATCH uses
the latest intended file type. Include `file_type` when replacing with a
different format. Size and basic format errors return 400. Deep parser errors,
page-limit violations and empty PDF/DOCX extraction appear on the job after
acknowledgment.

**Deploy.** Stop old writers and take a consistent backup of the database,
media directory and Chroma directory. Run `python backend/manage.py migrate`
before starting the updated workers. Existing records and chunks retain their
IDs and are served as revision zero. Their hash and count start unknown. Run
`python backend/manage.py recover_documents --backfill-legacy` with the original
stores mounted to inventory them without re-embedding. An absent legacy file
leaves its hash empty; existing vectors remain searchable.

**Recover.** Keep one dispatcher running with `recover_documents --watch`.
It scans SQL every five seconds and republishes due work. The broker transports
only integer job IDs. A worker claims a two-minute lease, renews it after each
batch of up to 32 chunks, and uses its claim token and the intended revision as
publication guards. Interrupted attempts replay deterministic chunk IDs.
Automatic attempts stop at three; permanent file-validation failures stop
immediately. Each worker has concurrency one, prefetch one, and a ten-minute
task limit. A stale or duplicate delivery cannot publish a superseded revision.

A successful upload still returns 201 (replacement 200). Follow `job_url` with
an authenticated GET for state, attempt count, completed/total chunks, start
and finish times, and safe failure reason. POST to the same URL to retry a
failed current revision. Browser clients send the normal CSRF header.
Cleanup jobs retain their own identifiers after deletion; operators can inspect
`RevisionWork` and requeue exhausted deletions with
`recover_documents --retry-failed-cleanup`. Pending and failed input bytes
are private SQL data and belong in protected database backups.

**Roll back.** Stop writers and restore the matching pre-upgrade database,
media and vector backups before deploying the old code. Reversing the schema
alone discards the work journal and the old application cannot read new vector
metadata. A backup restore also rolls back writes made since that backup.

## Separate web and worker deployment

**Compose.** Copy `.env.example` to `.env`, set a stable `DJANGO_SECRET_KEY`
and a random URL-safe `POSTGRES_PASSWORD`, then run
`docker compose up --build -d`. The one-shot `release` service migrates legacy
SQL before `web`, `worker` and `dispatcher` start; `release_b2b` migrates the
separate `privai_b2b` database before `web_b2b` (port 8001), `worker_b2b`,
`worker_b2b_cleanup` and the supervised `dispatcher_b2b` recovery process
start. Existing PostgreSQL volumes get `privai_b2b` non-destructively through
`ensure_b2b_database` or the documented `psql` procedure. Static assets are
collected at image build time. PostgreSQL, Redis and the Chroma HTTP service run
on the internal network; only ports 8000 (legacy) and 8001 (B2B) are published.
Media, model cache, PostgreSQL, Redis and Chroma have data-only volumes.
Configure HTTPS and production Django settings when exposing the web service.
See `docs/b2b-deployment.md` for supported targets, health checks, exact
startup/upgrade commands, recovery supervision and rollback commands.

**Render.** The Blueprint defines web, worker, dispatcher, managed PostgreSQL,
private Redis-compatible Key Value, and private Chroma with a data disk.
Supply a private S3 bucket, its region, and access credentials on the web
service; the worker references the same settings. The bucket requires object
read/write/delete access. Django serves downloads through the owner-checked
media route. Size web and worker instances for their model memory footprint.
Only the web service has a pre-deploy migration command. Deploy services from
the same revision and wait for that migration before draining the new queue.
The Procfile also defines distinct release, web, worker and dispatcher roles.

**Service checks.** `GET /ready/` checks the job schema and the Chroma
heartbeat. Broker downtime still permits SQL-backed uploads. Check Redis
with `docker compose exec broker redis-cli ping` and workers with
`docker compose exec worker celery -A privai_django inspect ping`. A
queued upload should progress after both Redis and the dispatcher recover.
For non-Compose development, start `chroma run --path /your/vector/data`
and point both Django processes at the same `CHROMA_HOST` and `CHROMA_PORT`.
Only a single-process isolated development run or test may use an embedded
index (explicit empty `CHROMA_HOST`). Never open one embedded directory from
both web and worker. Both processes must share storage and use the same
embedding model.

### Upgrade, backup and restore

1. Quiesce uploads and generation, stop the dispatcher and workers, and stop
   the web process. Take a PostgreSQL custom-format dump (for example,
   `pg_dump -Fc -f privai.dump` with private connection settings) or a
   consistent SQLite backup for an existing development deployment. Back up
   private media, including object versions if applicable. Stop Chroma before
   snapshotting its **entire** data directory, including indexes and metadata.
   Store these backups together with the application version, embedding model
   and configuration. Keep credentials in the deployment secret store.
2. For an existing Compose install, preserve the old named volumes. Its
   `sqlite_data` volume mounted the whole backend directory. Export the
   database before replacing that service. To transfer SQLite to empty
   PostgreSQL, run Django migrations on PostgreSQL, securely export Django
   records with `dumpdata --natural-foreign --exclude contenttypes --exclude
   auth.permission --output private-data.json` on the stopped SQLite
   deployment, and run `loaddata private-data.json` on the target with the
   matching application schema. Protect that file like a database backup.
   Verify owner, document, history and work-row counts before cutover. Apply
   remaining migrations once. Preserve all stored media keys.
3. To move an embedded index without re-embedding, copy the stopped Chroma
   directory into an empty server data volume and start the **same Chroma
   version** against that copy. Point web and worker at the server. Verify
   owner-scoped queries and legacy revision-zero results before unquiescing.
4. To restore, provision an empty database and restore its matching dump
   (`pg_restore --exit-on-error --no-owner --dbname=privai privai.dump` for
   PostgreSQL), then restore the media and Chroma snapshots. Start with an
   empty dedicated Redis broker. Run release migrations, start the worker and
   dispatcher, and verify a sample preview, search and job status before
   reopening writes. SQL recovers incomplete indexing and cleanup work. A
   rollback across the schema change uses the matching old code and backup set.

### Rebuild a vector server from originals

During maintenance, keep the source database and media fixed. Start a separate
empty Chroma server. In the worker environment, run:

```sh
python backend/manage.py rebuild_index --target-host new-vector-host --port 8000
```

Add `--ssl` for a TLS endpoint. The command reads published files via Django
storage and rebuilds active revisions with the same embedding model, revision
keys and bounded batch size. It refuses a nonempty target. If a required
original is missing, keep serving the old index and restore the missing file
or use the directory-copy migration to preserve vector-only legacy documents.
Discard an incomplete target and retry with an empty one. Verify search
against the new server, switch both web and worker to it, then resume writes.
Retain the old volume for rollback.

### Process-level verification

A local verification used Django HTTP, PostgreSQL 16, Redis, a separate
Celery worker and recovery process, and Chroma 1.5.9 over HTTP. The fixture
was an eight-chunk synthetic text document with a deliberately delayed
embedding model and one chunk per batch. Upload acknowledgment took 0.199 s;
listing documents during indexing took 0.055 s. After terminating the worker
following its first committed batch, the replacement completed attempt two
in 5.209 s (worker execution time, excluding queue and recovery delay).
A separate upload during a Redis outage returned in 0.080 s and subsequently
completed. Restarting services preserved search, preview and job state, and
cutover to a newly rebuilt vector server passed a search check. These are
functional measurements on the local host; production throughput depends on
the model, hardware and storage.

### Company workspaces and sign-in

Deploy the updated dependencies to web and worker processes. Back up SQL and stop old web writers before running `cd backend && python manage.py migrate` once per release. Existing files and conversations stay in each uploader's personal workspace. Vector collections retain their original names and revisions. Existing browser sessions, passwords and API JWTs continue to work.

Under **Workspaces**, create a team, invite a viewer or editor, and privately deliver the single-use invitation code to the named person. They sign in with the invited email and paste the code into **Join workspace**. Owners manage roles, revocation and cloud policy. Viewers can read and ask questions. Editors can also upload, replace, retry and delete team documents. Choose the team in the document upload form, or submit its numeric `workspace` field to `POST /api/documents/`. Omitting it uses the personal workspace. Upload destinations are fixed for the life of a document.

Team workspaces start with cloud generation disabled. Personal workspaces inherit the deployment's existing behavior until their owner disables cloud use. Cloud generation requires explicit selection, deployment permission, and permission from every workspace supplying input. A member's conversations remain private to that member. Reporting an answer shares the question, selected passage reference and reason with the uploader and current workspace owners through their review inbox. Global questions retain a question reference and source identifiers for reporting. Revocation takes effect on subsequent requests, including downloads, source links and history exports. Previously downloaded copies remain with their recipients.

To enable company sign-in, register a confidential OpenID Connect web client with authorization code flow, PKCE S256, signed ID tokens and the scopes `openid email`. Configure the exact HTTPS `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `OIDC_REDIRECT_URI=https://your-host/auth/company/callback/`. Keep callback query strings out of proxy access logs. A first-time company user needs a verified email. An existing password user signs in, opens **Workspaces**, confirms their password and authenticates at the provider with the matching verified email. Subsequent sign-ins use the issuer and subject pair. Disabling the provider leaves password sign-in available to password accounts.

For rollback after team use begins, take a fresh backup and stop writes. Restore the pre-release database, media and vector snapshots together with the matching previous release. Reversing the schema discards team memberships, identity links and reports. Review and reconcile post-release uploads and access changes before reopening the system.

### SharePoint document library

A workspace administrator can import one selected library and apply expiring source grants to its documents, citations and generated responses. See [SharePoint setup, access rules and recovery](docs/sharepoint.md).
