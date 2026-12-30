# B2B deployment, upgrade and rollback

The B2B product (`privai_django.settings_b2b`, `backend/manage_b2b.py`) and the
legacy RAG app (`privai_django.settings`, `backend/manage.py`) use different
`AUTH_USER_MODEL` classes and must run on **separate databases**. Compose keeps
the legacy database in `privai` and the B2B database in `privai_b2b`. Both are
stored in the same PostgreSQL 16 + pgvector container on the internal network,
but their schemas, migrations and data remain isolated.

## Supported deployment targets

| Target | Legacy app | B2B app | Notes |
| --- | --- | --- | --- |
| Docker Compose (`docker-compose.yml`) | Yes | Yes | Starts `release`, `web:8000`, `worker`, `dispatcher` and the B2B services `release_b2b`, `web_b2b:8001`, `worker_b2b`, `worker_b2b_cleanup`, `dispatcher_b2b`. Uses separate databases and a shared media volume. |
| Render Blueprint (`render.yaml`) | Yes | No | The Blueprint only defines the legacy web, Celery worker, document dispatcher, Chroma, Redis and one PostgreSQL database. It has no B2B database, B2B services or B2B migration job. Do not point a B2B service at that database. |
| Procfile (`Procfile`) | Yes | No | Process types are legacy `release`, `web`, Celery `worker` and `dispatcher` only; no B2B process types are declared. |
| Manual host / process manager | Yes | Yes | Run PostgreSQL 16 + pgvector, migrate `privai_b2b` with `manage_b2b.py`, serve the SPA from the B2B web process, and supervise `worker_b2b`, `worker_b2b_cleanup` and `recover_b2b --watch`. |

Compose publishes the legacy app on port `8000` and the B2B app on port `8001`.
The frontend bundle is built in the Docker image and served by the B2B process
from `/app/` with hashed assets under `/static/frontend/`.

## What Compose runs for B2B

- `release_b2b` — one-shot migration job (`ensure_b2b_database` followed by
  `migrate --noinput`). It waits for PostgreSQL readiness and completes before
  B2B web/workers start.
- `web_b2b` — Gunicorn on port `8001`; `/ready/` requires both PostgreSQL and
  pgvector (`SELECT 1 FROM pg_extension WHERE extname = 'vector'`).
- `worker_b2b` — durable `jobs_app` worker for `ingestion` and embedding jobs.
- `worker_b2b_cleanup` — separate durable worker for `cleanup_file` and
  `cleanup_index` jobs queued when a document is purged.
- `dispatcher_b2b` — supervised `recover_b2b --watch` process. Every 30 seconds
  it requeues expired job leases, settles abandoned `generating` drafts (and
  releases their generation quota reservation) and releases expired quota
  reservations. It has `restart: unless-stopped`.

All B2B services receive `DJANGO_SETTINGS_MODULE=privai_django.settings_b2b`,
`DATABASE_URL=postgresql://privai:...@sql:5432/privai_b2b`, and a read-only
`LEGACY_DATABASE_URL` alias pointing at `privai` for `inventory_legacy` and
legacy-import commands. Normal B2B requests never use the legacy alias.

## Health checks and supervision

| Service | Health check |
| --- | --- |
| `web_b2b` | `GET /ready/` (database and pgvector). `GET /health/` is a liveness endpoint. Both are exempt from SSL redirects so container/local checks work behind TLS proxies. |
| `worker_b2b`, `worker_b2b_cleanup` | The worker loop refreshes `/tmp/privai-b2b-worker-heartbeat` on startup, each poll and each job heartbeat. Compose fails the health check if the file is missing or older than 90 seconds. |
| `dispatcher_b2b` | `recover_b2b --watch` refreshes the same heartbeat file on every scan. |
| `sql` / `broker` / `vectors` | Existing `pg_isready`, `redis-cli ping` and Chroma heartbeat checks. Legacy `web` and `worker` keep their existing `/ready/` and Celery ping checks. |

`.env` must define `POSTGRES_PASSWORD` as a URL-safe value (Compose interpolates
it into both database URLs). `.env.example` is the template; never overwrite an
existing private `.env`.

## Clean Compose installation

```sh
# From the repository root. Configure secrets once.
cp .env.example .env    # if .env does not exist yet
# Edit .env: stable DJANGO_SECRET_KEY, URL-safe POSTGRES_PASSWORD,
# ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS; for non-DEBUG B2B also set
# OPENAI_API_KEY / providers or explicitly configure DEMO_MODE.

docker compose up --build -d
docker compose ps
```

Fresh SQL initialization runs `docker/sql-init/01-create-b2b-db.sql` and creates
`privai_b2b` alongside `privai`. The one-shot `release` and `release_b2b`
services migrate each database independently before their web/worker services
start.

Verify the installation:

```sh
# Both readiness endpoints (legacy 8000, B2B 8001)
curl --fail http://localhost:8000/ready/
curl --fail http://localhost:8001/ready/
curl --fail http://localhost:8001/health/

# Separate databases exist and B2B has pgvector
docker compose exec -T sql psql -U privai -d postgres -tAc \
  "SELECT datname FROM pg_database WHERE datname IN ('privai','privai_b2b') ORDER BY datname;"
docker compose exec -T sql psql -U privai -d privai_b2b -tAc \
  "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"

# Migrations are fully applied in each independent database
docker compose exec -T web python backend/manage.py migrate --check
docker compose exec -T web_b2b python backend/manage_b2b.py migrate --check

# B2B frontend is served with hashed assets
curl -fsS http://localhost:8001/app/ | grep -F '/static/frontend/'
```

To confirm separation explicitly, compare `django_migrations` rows: `privai`
contains legacy app migrations (`auth_app`, `document_app`, `feedback_app`,
`frontend_app`) and `privai_b2b` contains the B2B apps (`core_app`,
`knowledge_app`, `support_app`, `billing_app`, `jobs_app`, `migration_app`).
Neither database should contain the other product's app tables.

```sh
docker compose exec -T sql psql -U privai -d privai -tAc \
  "SELECT DISTINCT app FROM django_migrations ORDER BY app;"
docker compose exec -T sql psql -U privai -d privai_b2b -tAc \
  "SELECT DISTINCT app FROM django_migrations ORDER BY app;"
```

## Upgrade an existing PostgreSQL volume

The SQL init directory only runs when the PostgreSQL data directory is empty.
An existing `privai_sql_data` volume therefore contains only `privai` until
`privai_b2b` is created. The `release_b2b` service also calls the idempotent
`ensure_b2b_database` command (creating the database only when absent), but the
following manual procedure is the explicit non-destructive path and works with
older Compose files:

1. **Back up before changing anything.** Stop B2B services if they already
   exist, then take a custom-format dump of each database and a media archive.
   Do not remove volumes or use `docker compose down -v`.

   ```sh
   docker compose stop web_b2b worker_b2b worker_b2b_cleanup dispatcher_b2b 2>/dev/null || true
   stamp=$(date +%Y%m%d%H%M%S)
   docker compose exec -T sql pg_dump -U privai -d privai -Fc > "privai-${stamp}.dump"
   docker compose exec -T sql pg_dump -U privai -d privai_b2b -Fc > "privai_b2b-${stamp}.dump" 2>/dev/null || true
   docker run --rm -v privai_media_data:/media:ro -v "$PWD":/backup alpine \
     tar czf "/backup/media-${stamp}.tgz" -C /media .
   ```

2. **Create `privai_b2b` non-destructively on the existing volume.** The guard
   checks `pg_database` first and never drops, renames or modifies `privai`.
   Repeat the verify command before and after.

   ```sh
   docker compose up -d sql
   docker compose exec -T sql psql -U privai -d postgres -tAc \
     "SELECT 1 FROM pg_database WHERE datname = 'privai_b2b'" | grep -qx 1 || \
     docker compose exec -T sql psql -U privai -d postgres -v ON_ERROR_STOP=1 \
       -c "CREATE DATABASE privai_b2b OWNER privai"

   docker compose exec -T sql psql -U privai -d postgres -tAc \
     "SELECT datname FROM pg_database WHERE datname IN ('privai','privai_b2b') ORDER BY datname;"
   ```

   Both `privai` and `privai_b2b` must be listed. Creating the B2B database does
   not touch legacy rows or media. If `privai_b2b` already exists, the command
   is a no-op.

3. **Start the upgraded stack on the existing volumes.**

   ```sh
   docker compose up --build -d
   docker compose ps
   ```

   `release` applies any legacy migrations to `privai`;
   `release_b2b` runs `ensure_b2b_database` (no-op now) and applies B2B
   migrations to `privai_b2b`. Existing `sql_data`, `media_data`,
   `broker_data`, `vector_data` and `model_cache` volumes are preserved.

4. **Verify the upgrade:** run the readiness, database, pgvector, migration and
   frontend checks from the clean-installation section, and verify a previously
   stored document still previews/downloads from the shared media volume. Legacy
   data must remain in `privai` and B2B data only in `privai_b2b`.

## B2B recovery and cleanup operations

```sh
# Supervised combined recovery (the dispatcher_b2b service runs this)
docker compose exec -T web_b2b python backend/manage_b2b.py recover_b2b --watch --interval 30

# Single scan (safe to run from cron/CI)
docker compose exec -T web_b2b python backend/manage_b2b.py recover_b2b

# Individual recovery commands
docker compose exec -T web_b2b python backend/manage_b2b.py recover_jobs --watch
docker compose exec -T web_b2b python backend/manage_b2b.py recover_quotas --watch
docker compose exec -T web_b2b python backend/manage_b2b.py recover_drafts --watch --older-than-minutes 10

# Drain queued cleanup work once (normal operation uses worker_b2b_cleanup)
docker compose exec -T worker_b2b_cleanup python manage_b2b.py run_worker --queues=cleanup --once

# Inspect cleanup and ingestion workers
docker compose ps worker_b2b worker_b2b_cleanup dispatcher_b2b
```

Purge (`DELETE /api/v2/organizations/<org_id>/knowledge/<document_id>/purge/`)
queues `cleanup_file` and `cleanup_index` jobs before deleting the row. The
cleanup worker removes the stored original from the shared `media_data` volume
and deletes chunk rows. Cleanup jobs survive a worker restart because they live
in `privai_b2b.jobs`.

Media persistence: `media_data` is mounted at `/app/backend/media` in
`web_b2b`, `worker_b2b`, `worker_b2b_cleanup` and `dispatcher_b2b`. Restarting or
recreating containers (`docker compose restart ...`, `docker compose up -d
--force-recreate ...`) keeps uploaded originals. Back up that volume together
with `privai_b2b` before upgrades. For a private S3-compatible store, configure
`AWS_STORAGE_BUCKET_NAME`, `AWS_S3_REGION_NAME` (and optionally
`AWS_S3_ENDPOINT_URL`), `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` for all
B2B services instead of relying on the local volume.

## Manual (non-Compose) B2B startup commands

```sh
export DJANGO_SETTINGS_MODULE=privai_django.settings_b2b
export DEBUG=True                    # production: use DEBUG=False plus secrets/providers
export DATABASE_URL='postgresql://privai:URL_SAFE_PASSWORD@127.0.0.1:5432/privai_b2b'

python backend/manage_b2b.py ensure_b2b_database
python backend/manage_b2b.py migrate --noinput
(cd frontend && npm ci && npm run build)
python backend/manage_b2b.py collectstatic --noinput

gunicorn --chdir backend privai_django.wsgi:application \
  --bind 0.0.0.0:8001 --workers 1 --threads 2 --timeout 600

# Separate supervised processes with the same environment:
python backend/manage_b2b.py run_worker --queues=ingestion
python backend/manage_b2b.py run_worker --queues=cleanup
python backend/manage_b2b.py recover_b2b --watch --interval 30
```

## Rollback commands

Never use `docker compose down -v` on a deployment with real data: it deletes
the SQL, media, broker, vector and model volumes.

**Disable only B2B while keeping the legacy app running:**

```sh
docker compose stop web_b2b worker_b2b worker_b2b_cleanup dispatcher_b2b
docker compose ps
```

**Restore `privai_b2b` to a pre-upgrade dump** (legacy `privai` and media are
untouched; replace `<stamp>` with the backup timestamp):

```sh
docker compose stop web_b2b worker_b2b worker_b2b_cleanup dispatcher_b2b
docker compose exec -T sql psql -U privai -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE privai_b2b WITH (FORCE)"
docker compose exec -T sql psql -U privai -d postgres -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE privai_b2b OWNER privai"
docker compose exec -T sql pg_restore -U privai -d privai_b2b \
  --no-owner --exit-on-error < "privai_b2b-<stamp>.dump"
docker compose up -d web_b2b worker_b2b worker_b2b_cleanup dispatcher_b2b
curl --fail http://localhost:8001/ready/
```

**Full application rollback to a previous revision:** stop writers, restore the
matching pre-upgrade `privai` and `privai_b2b` dumps and the `media_data`
archive, check out the previous revision, and start the stack built from that
revision. If that revision's Compose file has no B2B services, only legacy
services start.

```sh
docker compose stop web web_b2b worker worker_b2b worker_b2b_cleanup dispatcher dispatcher_b2b
docker compose exec -T sql pg_restore -U privai -d privai \
  --clean --if-exists --no-owner --exit-on-error < "privai-<stamp>.dump"
docker run --rm -v privai_media_data:/media -v "$PWD":/backup alpine \
  sh -c 'rm -rf /media/* && tar xzf /backup/media-<stamp>.tgz -C /media'
git checkout <previous-revision>
docker compose up --build -d
curl --fail http://localhost:8000/ready/
```

After a rollback, run the migration checks and sample upload/search checks for
the restored revision. Keep the pre-upgrade dumps and media archive until the
rolled-back deployment is confirmed healthy.
