# Stage 3 — Product Catalog, Customers & Knowledge Eligibility API

**Status:** implemented and covered by 58 `knowledge_app` tests (101 B2B tests
total) on SQLite. PostgreSQL, OpenAI and the React UI are still pending.

The catalog is the shared vocabulary for support: a **product** has an
explicitly ordered list of **releases**; a **customer account** has one or
more **environments** pinned to a product, release, subscription plan and
deployment type. Knowledge documents are then scoped to releases and, when
customer-visible, optionally restricted to named customers.

All routes live under `/api/v2/organizations/<org_id>/`. Every request
resolves the tenant from the authenticated user's membership. A non-member
receives **404**, never 403, so organization existence is not disclosed.

## Endpoints

| Method | Path | Write role |
| --- | --- | --- |
| GET/POST | `products/` | knowledge_manager |
| GET/PATCH/PUT/DELETE | `products/<product_id>/` | knowledge_manager |
| GET/POST | `products/<product_id>/releases/` | knowledge_manager |
| GET/PATCH/PUT/DELETE | `products/<product_id>/releases/<release_id>/` | knowledge_manager |
| GET/POST | `subscription-plans/` | knowledge_manager |
| GET/PATCH/PUT/DELETE | `subscription-plans/<plan_id>/` | knowledge_manager |
| GET/POST | `deployment-types/` | knowledge_manager |
| GET/PATCH/PUT/DELETE | `deployment-types/<deployment_type_id>/` | knowledge_manager |
| GET/POST | `customers/` | support_agent |
| GET/PATCH/PUT/DELETE | `customers/<customer_id>/` | support_agent |
| GET/POST | `customers/<customer_id>/environments/` | support_agent |
| GET/PATCH/PUT/DELETE | `customers/<customer_id>/environments/<environment_id>/` | support_agent |
| GET/POST | `knowledge/` | support_agent (drafts) |
| GET/PATCH/PUT/DELETE | `knowledge/<document_id>/` | support_agent; knowledge_manager once approved |
| POST | `knowledge/<document_id>/submit/` | support_agent |
| POST | `knowledge/<document_id>/approve/` | knowledge_manager |
| POST | `knowledge/<document_id>/reject/` | knowledge_manager |
| POST | `knowledge/<document_id>/archive/` | knowledge_manager |
| GET | `knowledge/<document_id>/revisions/` | any member (list, newest first) |
| GET | `knowledge/<document_id>/revisions/<revision>/` | any member |
| GET/POST | `knowledge/<document_id>/releases/` | knowledge_manager |
| GET/PATCH/PUT/DELETE | `knowledge/<document_id>/releases/<rule_id>/` | knowledge_manager |
| GET/POST | `knowledge/<document_id>/customers/` | knowledge_manager |
| DELETE | `knowledge/<document_id>/customers/<restriction_id>/` | knowledge_manager |

Read access is available to every member (including `support_agent`). Write
access is the role shown; higher roles inherit it. Deleting a document via
`DELETE knowledge/<id>/` **archives** it instead of removing the row, so the
withdrawal is immediate and auditable.

List endpoints are paginated (`PAGE_SIZE`, default 20) and return
`{"count", "next", "previous", "results"}`. Documents additionally accept
`?approval_status=`, `?classification=` and `?search=` (title contains).

## Release ordering

Releases always use the integer `release_order`, never string comparison.
`1.10` can therefore sort after `1.9`. Uniqueness is enforced on
`(product, version)` and `(product, release_order)`.

A release interval is inclusive and evaluated with `release_order`:

- `applies_from_release` only: applies from that order upward.
- `applies_from_release` + `applies_to_release`: both endpoints must belong
  to the same product and the end order must not precede the start order.

## Eligibility rules

`knowledge_app/eligibility.py` is the single source of truth for retrieval,
drafting and API filtering. A document is eligible when **all** of these hold:

1. The organization is active.
2. `approval_status == approved`.
3. `active_revision` is not null.
4. `expires_at` is null or in the future.

Release scope:

| Rule rows | Meaning |
| --- | --- |
| none | Applies to every release (and to context without a release) |
| any `is_universal` | Applies to every release |
| exact `release` row | Applies only to that release |
| interval row | Applies inside the inclusive order range |

Customer scope:

| Restriction rows | Meaning |
| --- | --- |
| none | Shared with the whole organization |
| one or more | Only the named customer accounts may use it |

An internal retrieval request without a customer context excludes every
customer-restricted document. A customer request includes documents with no
restriction plus documents explicitly restricted to that customer.
`customer_visible_only=True` further requires `classification=customer_visible`
for customer-facing generation.

## Approval lifecycle

```
draft ──submit──▶ pending_review ──approve──▶ approved ──archive──▶ archived
  ▲                     │                        │
  └──────reject─────────┘                        └── new revision stays
                                                     inactive until approved
```

- Manual articles (`file_type=article`) create an immutable `DocumentRevision`
  immediately, with `embedding_model=''` and `embedding_dimensions=0` until
  the ingestion pipeline processes them.
- Binary uploads (`pdf`, `docx`) accepted only as metadata for now receive
  `requires_reupload=True` and cannot be approved until an original is
  ingested and a processed revision exists.
- Editing an approved document appends a new revision but leaves
  `active_revision` on the last approved revision, so the previous eligible
  content keeps grounding answers until re-approval.
- Approval requires a current revision with extracted text and rejects
  expired documents.
- Removal (DELETE/archive) sets `active_revision=None`, which withdraws the
  document from retrieval immediately. Cleanup jobs are introduced with the
  ingestion stage.

## Tenant isolation and validation

- `core_app/tenancy.py` resolves `(organization, membership)` once per
  request; every queryset is filtered by that organization.
- Related-object fields (`product`, `release`, `subscription_plan`,
  `deployment_type`, `customer_account`) have tenant-filtered querysets, so a
  cross-tenant UUID is a validation error rather than a lookup.
- `CustomerEnvironment.release` must belong to the submitted `product`.
- Only one environment per customer may be `is_primary`; setting a new one
  clears the previous flag.
- Products and releases referenced by a customer environment cannot be
  deleted (`409 conflict`); plans and deployment types are `SET_NULL`.

## Tests

```bash
cd backend
DATABASE_URL='' SQLITE_PATH=/tmp/privai-b2b-test.sqlite3 DEBUG=True \
  python manage.py test knowledge_app \
  --settings=privai_django.settings_b2b
```

Coverage includes: role enforcement, tenant isolation, slug derivation and
uniqueness, explicit release ordering, protected deletes, customer
environment consistency, manual-article revisions, approval/rejection/archive,
approved-edit revision preservation, release exact/universal/interval rules,
customer restrictions and the shared eligibility service.

## Known limitations

- No original-file upload or Docling extraction yet; binary documents are
  metadata-only and flagged `requires_reupload`.
- No OpenAPI schema generation yet (`drf-spectacular` is not installed).
- The React catalog UI is not built; only the API and Django test suite exist.
- Expired documents are excluded by the eligibility query but are not
  automatically archived or flagged for review.
- Approval is document-level; the schema does not yet store per-revision
  approval decisions or reviewer history.
- No audit log for catalog or approval changes yet.
