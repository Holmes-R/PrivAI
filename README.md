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
request attempts ingestion after commit. During a replacement, the file,
preview, download and search results continue to use the last published revision.
The document API exposes `revision`, `active_revision`, `ingestion_status`,
`chunk_count`, `content_hash` and `failure_reason`. A failed first upload has
no active revision. Repeating a file-only PATCH with identical bytes and type
reuses its revision. Only a successful publication changes the active pointer.

Set `DOCUMENT_MAX_BYTES` (default 10 MiB), `DOCUMENT_MAX_PDF_PAGES` (200)
and `DOCUMENT_MAX_DOCX_BYTES` (40 MiB uncompressed). File-only PATCH uses
the latest intended file type. Include `file_type` when replacing with a
different format. Malformed files and files with no extractable text return 400.

**Deploy.** Stop old writers and take a consistent backup of the database,
media directory and Chroma directory. Run `python backend/manage.py migrate`
before starting the updated workers. Existing records and chunks retain their
IDs and are served as revision zero. Their hash and count start unknown. Run
`python backend/manage.py recover_documents --backfill-legacy` with the original
stores mounted to inventory them without re-embedding. An absent legacy file
leaves its hash empty; existing vectors remain searchable.

**Recover.** Run `python backend/manage.py recover_documents` after an
interruption and periodically on a worker with access to the same database,
media and vector stores. It retries incomplete indexing and file/vector
cleanup, returning nonzero if work remains. Indexing retries write deterministic
chunk IDs and recheck the intended revision under a database write lock.
Deletion commits cleanup identifiers alongside removal of the document;
physical cleanup can finish later. The database temporarily holds upload bytes
for pending or failed work and should receive the same protections as media.

**Roll back.** Stop writers and restore the matching pre-upgrade database,
media and vector backups before deploying the old code. Reversing the schema
alone discards the work journal and the old application cannot read new vector
metadata. A backup restore also rolls back writes made since that backup.
