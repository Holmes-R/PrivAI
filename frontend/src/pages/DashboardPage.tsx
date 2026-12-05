import { Link, useParams } from 'react-router-dom'
import { useCustomers, useDocuments, useProducts } from '../hooks/useCatalog'
import { useOrg } from '../hooks/useSession'
import { formatDateTime } from '../lib/format'
import type { KnowledgeDocument } from '../types'
import {
  Badge,
  Card,
  EmptyState,
  ErrorBanner,
  LoadingPage,
  PageHeader,
} from '../components/ui'
import { errorMessage } from '../lib/api'

function statusTone(status: KnowledgeDocument['approval_status']) {
  switch (status) {
    case 'approved':
      return 'success' as const
    case 'pending_review':
      return 'warning' as const
    case 'rejected':
      return 'danger' as const
    case 'archived':
      return 'neutral' as const
    default:
      return 'info' as const
  }
}

export function DashboardPage() {
  const { orgId = '' } = useParams()
  const { organization, role, can, isLoading } = useOrg(orgId)
  const products = useProducts(orgId)
  const customers = useCustomers(orgId)
  const documents = useDocuments(orgId, {})

  if (isLoading || products.isLoading || customers.isLoading || documents.isLoading) {
    return <LoadingPage />
  }

  if (!organization) {
    return (
      <EmptyState
        title="Workspace not found"
        description="You are not a member of this organization, or it no longer exists."
        action={<Link to="/">Go to your workspace</Link>}
      />
    )
  }

  const docs = documents.data ?? []
  const approved = docs.filter((doc) => doc.approval_status === 'approved')
  const attention = docs.filter(
    (doc) =>
      doc.requires_reupload ||
      doc.approval_status === 'pending_review' ||
      doc.approval_status === 'rejected' ||
      (doc.approval_status === 'approved' &&
        doc.active_revision !== null &&
        doc.active_revision !== doc.revision),
  )
  const recent = docs.slice(0, 6)

  return (
    <div className="page">
      <PageHeader
        eyebrow={organization.name}
        title="Workspace overview"
        description="Catalog coverage, customer environments and the knowledge that can ground a reply today."
        actions={
          can('knowledge_manager') ? (
            <Link className="btn btn-primary" to={`/orgs/${orgId}/knowledge`}>
              Open knowledge
            </Link>
          ) : null
        }
      />

      {products.isError || customers.isError || documents.isError ? (
        <ErrorBanner
          message={errorMessage(
            products.error || customers.error || documents.error,
          )}
        />
      ) : null}

      <section className="stat-grid" aria-label="Workspace totals">
        <Card className="stat-card">
          <p className="stat-label">Products</p>
          <p className="stat-value">{products.data?.length ?? 0}</p>
          <Link to={`/orgs/${orgId}/products`}>Manage catalog</Link>
        </Card>
        <Card className="stat-card">
          <p className="stat-label">Customer accounts</p>
          <p className="stat-value">{customers.data?.length ?? 0}</p>
          <Link to={`/orgs/${orgId}/customers`}>Manage customers</Link>
        </Card>
        <Card className="stat-card">
          <p className="stat-label">Approved knowledge</p>
          <p className="stat-value">{approved.length}</p>
          <span className="stat-meta">of {docs.length} documents</span>
        </Card>
        <Card className="stat-card">
          <p className="stat-label">Needs attention</p>
          <p className="stat-value">{attention.length}</p>
          <Link to={`/orgs/${orgId}/knowledge?status=pending_review`}>
            Review queue
          </Link>
        </Card>
      </section>

      {role ? (
        <p className="role-note">
          Signed in as <strong>{role.replace('_', ' ')}</strong>.{' '}
          {can('knowledge_manager')
            ? 'You can approve knowledge and manage the catalog.'
            : 'You can draft documents and manage customer environments.'}
        </p>
      ) : null}

      <div className="split-grid">
        <Card>
          <div className="card-header">
            <h2>Recent knowledge</h2>
            <Link to={`/orgs/${orgId}/knowledge`}>View all</Link>
          </div>
          {recent.length === 0 ? (
            <EmptyState
              title="No documents yet"
              description="Create a manual article or upload a source document to start grounding replies."
              action={
                <Link
                  className="btn btn-secondary"
                  to={`/orgs/${orgId}/knowledge`}
                >
                  Create knowledge
                </Link>
              }
            />
          ) : (
            <ul className="record-list">
              {recent.map((document) => (
                <li key={document.id}>
                  <Link
                    to={`/orgs/${orgId}/knowledge/${document.id}`}
                    className="record-link"
                  >
                    <span className="record-title">{document.title}</span>
                    <span className="record-meta">
                      <Badge tone={statusTone(document.approval_status)}>
                        {document.approval_status.replace('_', ' ')}
                      </Badge>
                      <span className="mono">rev {document.revision}</span>
                      <span>{formatDateTime(document.updated_at)}</span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card>
          <div className="card-header">
            <h2>Needs attention</h2>
          </div>
          {attention.length === 0 ? (
            <p className="quiet">
              Nothing is waiting. Drafts appear here when they need review,
              re-upload or re-approval.
            </p>
          ) : (
            <ul className="record-list">
              {attention.slice(0, 6).map((document) => (
                <li key={document.id}>
                  <Link
                    to={`/orgs/${orgId}/knowledge/${document.id}`}
                    className="record-link"
                  >
                    <span className="record-title">{document.title}</span>
                    <span className="record-meta">
                      {document.requires_reupload ? (
                        <Badge tone="danger">Re-upload required</Badge>
                      ) : null}
                      {document.active_revision !== null &&
                      document.active_revision !== document.revision ? (
                        <Badge tone="warning">New revision unapproved</Badge>
                      ) : null}
                      {document.approval_status === 'pending_review' ? (
                        <Badge tone="warning">Pending review</Badge>
                      ) : null}
                      {document.approval_status === 'rejected' ? (
                        <Badge tone="danger">Rejected</Badge>
                      ) : null}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  )
}
