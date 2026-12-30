# Stage 3b — React frontend (auth, catalog, knowledge)

**Status:** implemented and type-checked/built locally. No component or
Playwright suite yet. The API is documented in
`docs/stage-2-auth-api.md` and `docs/stage-3-catalog-api.md`.

The frontend is a React 18 + TypeScript + Vite SPA using TanStack Query and
Headless UI. It authenticates with Django's **HttpOnly session cookie** and
CSRF token rather than storing JWTs in the browser.

## Running locally

```bash
# terminal 1 — API
cd backend
DEBUG=True DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b.sqlite3 \
  python manage.py migrate --settings=privai_django.settings_b2b
DEBUG=True DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b.sqlite3 \
  python manage.py runserver 8000 --settings=privai_django.settings_b2b

# terminal 2 — SPA
cd frontend
npm ci
npm run dev          # http://localhost:3000, proxies /api and /media
```

Set `CSRF_TRUSTED_ORIGINS=http://localhost:3000` (already in
`.env.example.v2`) so the proxied CSRF `Origin` is accepted while developing
at port 3000. The dev proxy targets `http://localhost:8000` by default; set
`VITE_API_TARGET=http://localhost:8001` when the B2B app is running through
Docker Compose instead.

The router basename is `/` in Vite development and `/app` in production
builds, matching Django's mount point. Override it only for an unusual mount
with `VITE_APP_BASENAME`.

## Production build

```bash
cd frontend
npm ci
npm run build                 # writes backend/static/frontend
cd ../backend
python manage.py collectstatic --noinput --settings=privai_django.settings_b2b
```

Vite's production base is `/static/frontend/`. Django serves the app at
`/app/` and any client route under it, and `/` redirects to `/app/`. The app
and API therefore share one origin, so the session cookie is first-party.
`collectstatic` (WhiteNoise) serves the hashed assets.

`core_app/spa.py` returns `503` with a build instruction if
`frontend/index.html` is missing; it never exposes a directory listing.

## Authentication flow

1. On boot the SPA calls `GET /api/v2/auth/csrf/`, which sets the
   non-HttpOnly `csrftoken` cookie.
2. Login posts to `/api/v2/auth/session/login/`; axios sends
   `X-CSRFToken` from the cookie. Django creates the HttpOnly session.
3. Every request includes cookies (`withCredentials`); logout posts to
   `/api/v2/auth/session/logout/`, which is CSRF-protected and destroys the
   session.
4. An expired or missing session yields `401`; `ProtectedLayout` redirects to
   `/login` and returns the user to the original path after sign-in.
5. Registration creates an unverified account. The UI shows a verification
   notice; in development the link comes from the console email backend.

## Routes

| Route | Screen |
| --- | --- |
| `/login`, `/register` | Session login and email-verified registration |
| `/` | Redirect to the first workspace (or onboarding) |
| `/orgs/:orgId` | Dashboard: totals, recent knowledge, attention queue |
| `/orgs/:orgId/products` | Product cards and create dialog |
| `/orgs/:orgId/products/:productId` | Ordered releases, inline edit/delete |
| `/orgs/:orgId/customers` | Customer accounts |
| `/orgs/:orgId/customers/:customerId` | Environments (product/release/plan/deployment/primary) |
| `/orgs/:orgId/knowledge` | Search/status filters and manual article creation |
| `/orgs/:orgId/knowledge/:documentId` | Sanitized preview, revisions, approval actions, release rules, customer restrictions |

## Permission-aware UI

`useOrg` exposes the caller's role and `can(minimumRole)` (hierarchy:
`support_agent` < `knowledge_manager` < `administrator` < `owner`). The UI
hides writes the API would reject, but the API remains authoritative:

- **support_agent**: create/edit drafts, manage customers and environments,
  submit for review.
- **knowledge_manager**: everything above plus catalog writes, approve/reject/
  archive, release rules and customer restrictions.

Non-members receive `404` from every organization route; the SPA shows
“Workspace not found” rather than leaking existence.

## Rendering safety

Article text is rendered with `markdown-it` (`html: false`) and then
`DOMPurify.sanitize` before insertion. Raw HTML in knowledge content is never
executed. The only `dangerouslySetInnerHTML` is in `components/Markdown.tsx`.

Accessibility: labelled form controls, `aria-invalid`, error text linked with
`aria-describedby`, visible `:focus-visible` rings, a skip link, semantic
table headers, `role="alert"` errors, and reduced-motion support.

## Verification

```bash
cd frontend
npm run type-check
npm run build
# From backend/, against the built app:
DJANGO_SETTINGS_MODULE=privai_django.settings_b2b DEBUG=True \
  DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b.sqlite3 \
  python manage.py test core_app.test_browser --tag=browser
```

The browser regression test exercises the built bundle served by Django at
`/app/`: login redirect restoration, nested-route refresh, unknown routes,
logout protection and hashed static asset loading. Backend tests for the CSRF
bootstrap, session login, SPA serving and Stage 4 ingestion pass with the rest
of the B2B suite.

## Stage 4 upload and processing UI

- `KnowledgePage` has an **Upload file** dialog (PDF/DOCX/TXT/Markdown with
  optional title and classification) and the existing manual-article dialog.
- The list shows processing status, error text and polls every three seconds
  while any row is pending or processing.
- The detail page shows processing progress, failure messages and extracted
  page count, offers **Upload replacement** for binary documents and
  **Reprocess**, and polls the status endpoint until the revision settles.
- Revision rows show processing status, error text and the embedding model.

## Stage 6 support-case drafting UI

- The **Cases** section lists cases with status, message count and filters, and
  creates cases with a customer and optional environment (which pins the
  release).
- Case detail shows customer-visible and internal messages, adds messages,
  generates customer replies and internal notes as separate calls, edits drafts
  and copies or exports text.
- Draft cards show withdrawal/outdated warnings, escalation, clarifying
  questions, claim support checks, citations with revision/page/section and
  provider/token/latency metadata. Agents can save a draft as a saved answer or
  macro and submit categorized feedback.
- Generate requests send an `Idempotency-Key`; the key is retained across a
  failed attempt and cleared on success, so retrying does not duplicate a
  stored draft.

## Known gaps

- No Vitest/React Testing Library component suite; browser coverage is the
  SPA mount regression test above.
- No impact review, gap workflow, customer portal, billing or admin screens yet.
- Search/filters fetch every page for small catalogs; server-side pagination
  controls will be needed for large tenants.
- No offline/optimistic update strategy beyond query invalidation.
