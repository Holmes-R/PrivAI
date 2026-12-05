import { useMutation } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import {
  Link,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router-dom'
import {
  useAllReleases,
  useCustomers,
  useDeleteDocument,
  useDocument,
  useDocumentRestrictions,
  useDocumentRevisions,
  useDocumentStatus,
  useDocuments,
  useKnowledgeSearch,
  useOrgInvalidate,
  useReleaseRules,
  useReprocessDocument,
  useUploadDocument,
  useUploadRevision,
} from '../hooks/useCatalog'
import { useOrg } from '../hooks/useSession'
import { api, errorMessage, fieldError } from '../lib/api'
import {
  formatBytes,
  formatDate,
  formatDateTime,
  shortHash,
  titleCase,
} from '../lib/format'
import type { ApprovalStatus, DocumentRevision } from '../types'
import { Markdown } from '../components/Markdown'
import {
  Badge,
  Button,
  Card,
  DefinitionList,
  DialogShell,
  EmptyState,
  ErrorBanner,
  FormActions,
  InfoBanner,
  LoadingPage,
  PageHeader,
  Select,
  TextArea,
  TextInput,
} from '../components/ui'

const STATUS_OPTIONS = [
  { value: '', label: 'All statuses' },
  { value: 'draft', label: 'Draft' },
  { value: 'pending_review', label: 'Pending review' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'archived', label: 'Archived' },
]

export function statusTone(status: ApprovalStatus) {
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

interface ArticleForm {
  title: string
  content: string
  classification: 'internal_only' | 'customer_visible'
}

const EMPTY_ARTICLE: ArticleForm = {
  title: '',
  content: '',
  classification: 'internal_only',
}

function processingTone(status: string) {
  switch (status) {
    case 'ready':
      return 'success' as const
    case 'failed':
      return 'danger' as const
    case 'processing':
      return 'warning' as const
    default:
      return 'info' as const
  }
}

export function KnowledgePage() {
  const { orgId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const [searchParams, setSearchParams] = useSearchParams()
  const [searchInput, setSearchInput] = useState(
    searchParams.get('search') ?? '',
  )
  const status = searchParams.get('status') ?? ''
  const documents = useDocuments(orgId, {
    search: searchParams.get('search') ?? '',
    approval_status: status,
  })
  const invalidate = useOrgInvalidate(orgId)
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState<ArticleForm>(EMPTY_ARTICLE)
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [uploadTitle, setUploadTitle] = useState('')
  const [uploadClassification, setUploadClassification] = useState<
    'internal_only' | 'customer_visible'
  >('internal_only')

  const createDocument = useMutation({
    mutationFn: async (payload: ArticleForm) => {
      const { data } = await api.post(
        `/organizations/${orgId}/knowledge/`,
        {
          title: payload.title,
          content: payload.content,
          classification: payload.classification,
          file_type: 'article',
        },
      )
      return data
    },
    onSuccess: async (document: { id: string }) => {
      setOpen(false)
      setForm(EMPTY_ARTICLE)
      await invalidate()
      navigate(`/orgs/${orgId}/knowledge/${document.id}`)
    },
  })

  const uploadDocument = useUploadDocument(orgId)
  const evidenceSearch = useKnowledgeSearch(orgId)
  const [evidenceQuery, setEvidenceQuery] = useState('')

  if (isLoading || documents.isLoading) {
    return <LoadingPage />
  }

  if (!organization) {
    return (
      <EmptyState
        title="Workspace not found"
        description="You are not a member of this organization."
        action={<Link to="/">Go to your workspace</Link>}
      />
    )
  }

  function applySearch(event: FormEvent) {
    event.preventDefault()
    const next = new URLSearchParams(searchParams)
    if (searchInput.trim()) {
      next.set('search', searchInput.trim())
    } else {
      next.delete('search')
    }
    setSearchParams(next, { replace: true })
  }

  function changeStatus(value: string) {
    const next = new URLSearchParams(searchParams)
    if (value) {
      next.set('status', value)
    } else {
      next.delete('status')
    }
    setSearchParams(next, { replace: true })
  }

  function submitArticle(event: FormEvent) {
    event.preventDefault()
    createDocument.mutate(form)
  }

  function submitEvidenceSearch(event: FormEvent) {
    event.preventDefault()
    const query = evidenceQuery.trim()
    if (query.length >= 2) {
      evidenceSearch.mutate({ query })
    }
  }

  function submitUpload(event: FormEvent) {
    event.preventDefault()
    if (!uploadFile) {
      return
    }
    uploadDocument.mutate(
      {
        file: uploadFile,
        title: uploadTitle.trim() || undefined,
        classification: uploadClassification,
      },
      {
        onSuccess: (document) => {
          setUploadOpen(false)
          setUploadFile(null)
          setUploadTitle('')
          navigate(`/orgs/${orgId}/knowledge/${document.id}`)
        },
      },
    )
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={organization.name}
        title="Knowledge"
        description="Only approved, active and unexpired revisions can ground a draft. Customer-visible documents can be restricted to named accounts."
        actions={
          can('support_agent') ? (
            <div className="button-row">
              <Button variant="secondary" onClick={() => setUploadOpen(true)}>
                Upload file
              </Button>
              <Button onClick={() => setOpen(true)}>New article</Button>
            </div>
          ) : null
        }
      />

      <Card className="filter-bar">
        <form onSubmit={applySearch} className="filter-form">
          <TextInput
            label="Search titles"
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
            placeholder="Search knowledge"
          />
          <div className="filter-actions">
            <Button type="submit" variant="secondary">
              Search
            </Button>
            <Select
              label="Status"
              value={status}
              onChange={(event) => changeStatus(event.target.value)}
              options={STATUS_OPTIONS}
            />
          </div>
        </form>
      </Card>

      <Card>
        <div className="card-header">
          <h2>Evidence search</h2>
          <span className="mono quiet">hybrid</span>
        </div>
        <p className="quiet">
          Searches approved, eligible passages across exact identifiers,
          full-text and vector similarity. Use it to check what can ground a
          draft.
        </p>
        <form onSubmit={submitEvidenceSearch} className="filter-form">
          <TextInput
            label="Search evidence"
            value={evidenceQuery}
            onChange={(event) => setEvidenceQuery(event.target.value)}
            placeholder="error code, version or support question"
          />
          <div className="filter-actions">
            <Button
              type="submit"
              variant="secondary"
              disabled={
                evidenceSearch.isPending || evidenceQuery.trim().length < 2
              }
            >
              {evidenceSearch.isPending ? 'Searching…' : 'Search'}
            </Button>
          </div>
        </form>
        {evidenceSearch.isError ? (
          <ErrorBanner message={errorMessage(evidenceSearch.error)} />
        ) : null}
        {evidenceSearch.data ? (
          evidenceSearch.data.results.length === 0 ? (
            <p className="quiet">No eligible passage matched this query.</p>
          ) : (
            <ul className="record-list">
              {evidenceSearch.data.results.map((row) => (
                <li key={row.chunk_id} className="stack">
                  <div className="inline-record">
                    <Link
                      to={`/orgs/${orgId}/knowledge/${row.document_id}`}
                      className="record-title"
                    >
                      {row.title}
                    </Link>
                    <span className="mono quiet">
                      rev {row.revision}
                      {row.page_number ? ` · p${row.page_number}` : ''} ·{' '}
                      {row.score.toFixed(4)}
                    </span>
                  </div>
                  {row.section_title ? (
                    <p className="quiet">
                      Section: {row.section_title}
                    </p>
                  ) : null}
                  <p>{row.text}</p>
                  <div className="button-row">
                    {row.strategies.map((strategy) => (
                      <Badge key={strategy} tone="info">
                        {strategy}
                      </Badge>
                    ))}
                    {row.classification === 'customer_visible' ? (
                      <Badge tone="accent">Customer visible</Badge>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )
        ) : null}
      </Card>

      {documents.isError ? (
        <ErrorBanner message={errorMessage(documents.error)} />
      ) : null}

      {(documents.data ?? []).length === 0 ? (
        <EmptyState
          title="No matching knowledge"
          description="Create a manual article, or clear the filters to see the whole library."
          action={
            can('support_agent') ? (
              <Button onClick={() => setOpen(true)}>Create article</Button>
            ) : undefined
          }
        />
      ) : (
        <Card>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Document</th>
                  <th scope="col">Classification</th>
                  <th scope="col">Status</th>
                  <th scope="col">Processing</th>
                  <th scope="col">Revision</th>
                  <th scope="col">Eligible</th>
                  <th scope="col">Updated</th>
                </tr>
              </thead>
              <tbody>
                {(documents.data ?? []).map((document) => (
                  <tr key={document.id}>
                    <td>
                      <Link
                        to={`/orgs/${orgId}/knowledge/${document.id}`}
                        className="record-title"
                      >
                        {document.title}
                      </Link>
                      <p className="quiet table-note mono">
                        {document.file_type} · rev {document.revision}
                        {document.active_revision !== null
                          ? ` · active ${document.active_revision}`
                          : ' · unpublished'}
                      </p>
                    </td>
                    <td>
                      <Badge
                        tone={
                          document.classification === 'customer_visible'
                            ? 'accent'
                            : 'neutral'
                        }
                      >
                        {document.classification === 'customer_visible'
                          ? 'Customer visible'
                          : 'Internal'}
                      </Badge>
                    </td>
                    <td>
                      <Badge tone={statusTone(document.approval_status)}>
                        {titleCase(document.approval_status)}
                      </Badge>
                      {document.requires_reupload ? (
                        <Badge tone="danger">Re-upload</Badge>
                      ) : null}
                    </td>
                    <td className="mono">{document.revision}</td>
                    <td>
                      <Badge tone={processingTone(document.processing_status)}>
                        {titleCase(document.processing_status)}
                      </Badge>
                      {document.processing_error ? (
                        <p className="quiet table-note">
                          {document.processing_error}
                        </p>
                      ) : null}
                    </td>
                    <td>
                      <Badge tone={document.is_eligible ? 'success' : 'neutral'}>
                        {document.is_eligible ? 'Yes' : 'No'}
                      </Badge>
                    </td>
                    <td>{formatDateTime(document.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <DialogShell
        open={open}
        onClose={() => setOpen(false)}
        title="New manual article"
        description="Manual articles are stored as immutable revisions and processed immediately."
      >
        {createDocument.isError ? (
          <ErrorBanner message={errorMessage(createDocument.error)} />
        ) : null}
        <form onSubmit={submitArticle} className="stack">
          <TextInput
            label="Title"
            value={form.title}
            onChange={(event) =>
              setForm({ ...form, title: event.target.value })
            }
            error={fieldError(createDocument.error, 'title')}
            maxLength={255}
            required
          />
          <Select
            label="Classification"
            value={form.classification}
            onChange={(event) =>
              setForm({
                ...form,
                classification: event.target.value as ArticleForm['classification'],
              })
            }
            options={[
              { value: 'internal_only', label: 'Internal only' },
              { value: 'customer_visible', label: 'Customer visible' },
            ]}
          />
          <TextArea
            label="Article content"
            value={form.content}
            onChange={(event) =>
              setForm({ ...form, content: event.target.value })
            }
            error={fieldError(createDocument.error, 'content')}
            hint="Markdown is supported. Raw HTML is not rendered."
            rows={10}
            required
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={createDocument.isPending}>
              {createDocument.isPending ? 'Creating…' : 'Create draft'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>

      <DialogShell
        open={uploadOpen}
        onClose={() => setUploadOpen(false)}
        title="Upload a document"
        description="PDF, DOCX, TXT and Markdown are supported. The file is processed in the background; approve it after processing completes."
      >
        {uploadDocument.isError ? (
          <ErrorBanner message={errorMessage(uploadDocument.error)} />
        ) : null}
        <form onSubmit={submitUpload} className="stack">
          <div className="field">
            <label className="field-label" htmlFor="upload-file">
              File
            </label>
            <input
              id="upload-file"
              type="file"
              accept=".pdf,.docx,.txt,.md,.markdown"
              onChange={(event) =>
                setUploadFile(event.target.files?.[0] ?? null)
              }
              required
            />
            <p className="field-hint">
              Maximum 10 MiB, 200 PDF pages and 40 MiB expanded DOCX.
            </p>
          </div>
          <TextInput
            label="Title (optional)"
            value={uploadTitle}
            onChange={(event) => setUploadTitle(event.target.value)}
            placeholder="Uses the filename when empty"
            maxLength={255}
          />
          <Select
            label="Classification"
            value={uploadClassification}
            onChange={(event) =>
              setUploadClassification(
                event.target.value as
                  | 'internal_only'
                  | 'customer_visible',
              )
            }
            options={[
              { value: 'internal_only', label: 'Internal only' },
              { value: 'customer_visible', label: 'Customer visible' },
            ]}
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setUploadOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={uploadDocument.isPending || !uploadFile}
            >
              {uploadDocument.isPending ? 'Uploading…' : 'Upload and process'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}

type RuleMode = 'universal' | 'exact' | 'interval'

interface RuleForm {
  mode: RuleMode
  release: string
  from: string
  to: string
}

const EMPTY_RULE: RuleForm = {
  mode: 'universal',
  release: '',
  from: '',
  to: '',
}

export function KnowledgeDetailPage() {
  const { orgId = '', documentId = '' } = useParams()
  const navigate = useNavigate()
  const { organization, can, isLoading } = useOrg(orgId)
  const document = useDocument(orgId, documentId)
  const revisions = useDocumentRevisions(orgId, documentId)
  const rules = useReleaseRules(orgId, documentId)
  const restrictions = useDocumentRestrictions(orgId, documentId)
  const customers = useCustomers(orgId)
  const catalog = useAllReleases(orgId)
  const invalidate = useOrgInvalidate(orgId)
  const deleteDocument = useDeleteDocument(orgId, documentId)
  const uploadRevision = useUploadRevision(orgId, documentId)
  const reprocess = useReprocessDocument(orgId, documentId)
  const [selectedRevision, setSelectedRevision] = useState<number | null>(null)
  const replacementInput = useRef<HTMLInputElement>(null)
  const [editingContent, setEditingContent] = useState(false)
  const [content, setContent] = useState('')
  const [ruleOpen, setRuleOpen] = useState(false)
  const [ruleForm, setRuleForm] = useState<RuleForm>(EMPTY_RULE)
  const [restrictionOpen, setRestrictionOpen] = useState(false)
  const [restrictionCustomer, setRestrictionCustomer] = useState('')

  const busy =
    document.data?.processing_status === 'pending' ||
    document.data?.processing_status === 'processing'
  const status = useDocumentStatus(orgId, documentId, busy)

  const action = useMutation({
    mutationFn: async (name: 'submit' | 'approve' | 'reject' | 'archive') => {
      await api.post(
        `/organizations/${orgId}/knowledge/${documentId}/${name}/`,
      )
    },
    onSuccess: async () => {
      await invalidate()
    },
  })

  const saveContent = useMutation({
    mutationFn: async (value: string) => {
      await api.patch(
        `/organizations/${orgId}/knowledge/${documentId}/`,
        { content: value },
      )
    },
    onSuccess: async () => {
      setEditingContent(false)
      await invalidate()
    },
  })

  const addRule = useMutation({
    mutationFn: async (form: RuleForm) => {
      const payload =
        form.mode === 'universal'
          ? { is_universal: true }
          : form.mode === 'exact'
            ? { release: form.release }
            : {
                applies_from_release: form.from,
                applies_to_release: form.to || null,
              }
      await api.post(
        `/organizations/${orgId}/knowledge/${documentId}/releases/`,
        payload,
      )
    },
    onSuccess: async () => {
      setRuleOpen(false)
      setRuleForm(EMPTY_RULE)
      await invalidate()
    },
  })

  const deleteRule = useMutation({
    mutationFn: async (ruleId: string) => {
      await api.delete(
        `/organizations/${orgId}/knowledge/${documentId}/releases/${ruleId}/`,
      )
    },
    onSuccess: async () => {
      await invalidate()
    },
  })

  const addRestriction = useMutation({
    mutationFn: async (customerId: string) => {
      await api.post(
        `/organizations/${orgId}/knowledge/${documentId}/customers/`,
        { customer_account: customerId },
      )
    },
    onSuccess: async () => {
      setRestrictionOpen(false)
      setRestrictionCustomer('')
      await invalidate()
    },
  })

  const deleteRestriction = useMutation({
    mutationFn: async (restrictionId: string) => {
      await api.delete(
        `/organizations/${orgId}/knowledge/${documentId}/customers/${restrictionId}/`,
      )
    },
    onSuccess: async () => {
      await invalidate()
    },
  })

  if (
    isLoading ||
    document.isLoading ||
    revisions.isLoading ||
    rules.isLoading ||
    restrictions.isLoading ||
    customers.isLoading ||
    catalog.isLoading
  ) {
    return <LoadingPage />
  }

  if (!organization || !document.data) {
    return (
      <EmptyState
        title="Document not found"
        description="This document does not exist in the selected workspace."
        action={<Link to={`/orgs/${orgId}/knowledge`}>Back to knowledge</Link>}
      />
    )
  }

  const value = document.data
  const revisionList = revisions.data ?? []
  const preview: DocumentRevision | undefined =
    selectedRevision === null
      ? revisionList[0]
      : revisionList.find((revision) => revision.revision === selectedRevision)
  const canWrite = can('knowledge_manager')
  const canEdit = can('support_agent') && value.approval_status !== 'archived'
  const canEditApproved = canWrite
  const editable = canEdit && (value.approval_status !== 'approved' || canEditApproved)
  const releaseName = (releaseId: string | null) => {
    if (!releaseId) {
      return '—'
    }
    const release = catalog.releases.find((row) => row.id === releaseId)
    if (!release) {
      return '—'
    }
    const product = catalog.products.find((row) => row.id === release.product)
    return product ? `${product.name} ${release.version}` : release.version
  }
  const releaseOptions = catalog.releases.map((release) => ({
    value: release.id,
    label: releaseName(release.id),
  }))
  const restrictedIds = new Set(
    (restrictions.data ?? []).map((row) => row.customer_account),
  )
  const availableCustomers = (customers.data ?? []).filter(
    (customer) => !restrictedIds.has(customer.id),
  )
  const latest = revisionList[0]
  const newerUnapproved =
    value.active_revision !== null && value.active_revision !== value.revision
  const expired =
    value.expires_at !== null && new Date(value.expires_at) < new Date()

  function openContentEditor() {
    setContent(latest?.extracted_text ?? '')
    setEditingContent(true)
  }

  function submitContent(event: FormEvent) {
    event.preventDefault()
    saveContent.mutate(content)
  }

  function submitRule(event: FormEvent) {
    event.preventDefault()
    addRule.mutate(ruleForm)
  }

  function submitRestriction(event: FormEvent) {
    event.preventDefault()
    addRestriction.mutate(restrictionCustomer)
  }

  function chooseReplacement(file: File | null) {
    if (file) {
      uploadRevision.mutate(file, {
        onSuccess: () => {
          if (replacementInput.current) {
            replacementInput.current.value = ''
          }
        },
      })
    }
  }

  const feedbackError =
    action.error ||
    saveContent.error ||
    addRule.error ||
    deleteRule.error ||
    addRestriction.error ||
    deleteRestriction.error ||
    deleteDocument.error ||
    uploadRevision.error ||
    reprocess.error

  return (
    <div className="page">
      <PageHeader
        eyebrow={
          <>
            <Link to={`/orgs/${orgId}/knowledge`}>Knowledge</Link> / document
          </>
        }
        title={value.title}
        description={`${titleCase(value.file_type)} · revision ${value.revision}`}
        actions={
          <div className="button-row">
            {canEdit && (value.approval_status === 'draft' || value.approval_status === 'rejected') ? (
              <Button
                variant="secondary"
                onClick={() => action.mutate('submit')}
                disabled={action.isPending}
              >
                Submit for review
              </Button>
            ) : null}
            {canWrite && value.approval_status === 'pending_review' ? (
              <Button
                onClick={() => action.mutate('approve')}
                disabled={action.isPending}
              >
                Approve
              </Button>
            ) : null}
            {canWrite && value.approval_status !== 'archived' ? (
              <Button
                variant="danger"
                onClick={() => action.mutate('archive')}
                disabled={action.isPending}
              >
                Archive
              </Button>
            ) : null}
            {canWrite ? (
              <Button
                variant="ghost"
                onClick={() => {
                  if (
                    window.confirm(
                      'Delete this document? It is archived immediately and withdrawn from retrieval.',
                    )
                  ) {
                    deleteDocument.mutate(undefined, {
                      onSuccess: () =>
                        navigate(`/orgs/${orgId}/knowledge`),
                    })
                  }
                }}
                disabled={deleteDocument.isPending}
              >
                Delete
              </Button>
            ) : null}
          </div>
        }
      />

      {feedbackError ? <ErrorBanner message={errorMessage(feedbackError)} /> : null}

      {value.requires_reupload ? (
        <InfoBanner tone="warning">
          The original file is missing or unreadable. This document cannot be
          approved until a new original is uploaded.
        </InfoBanner>
      ) : null}
      {busy ? (
        <InfoBanner tone="info">
          Processing revision {value.revision}
          {status.data?.job
            ? ` · ${status.data.job.progress_percent}% ${status.data.job.progress_message}`
            : '…'}{' '}
          This page refreshes automatically.
        </InfoBanner>
      ) : null}
      {value.processing_status === 'failed' ? (
        <InfoBanner tone="warning">
          Processing failed: {value.processing_error || 'Unknown error.'} Retry
          after fixing the source file.
        </InfoBanner>
      ) : null}
      {newerUnapproved ? (
        <InfoBanner tone="warning">
          Revision {value.revision} is not published. Revision{' '}
          {value.active_revision} still grounds answers until the new revision
          is approved.
        </InfoBanner>
      ) : null}
      {expired ? (
        <InfoBanner tone="warning">
          This document expired on {formatDate(value.expires_at)} and is
          excluded from retrieval.
        </InfoBanner>
      ) : null}
      {value.approval_status === 'archived' ? (
        <InfoBanner tone="info">
          Archived documents are read-only and never used for retrieval.
        </InfoBanner>
      ) : null}

      <div className="detail-grid">
        <div className="stack">
          <Card>
            <div className="card-header">
              <h2>Content</h2>
              <div className="button-row">
                {revisionList.length > 0 ? (
                  <Select
                    label="Preview revision"
                    value={String(preview?.revision ?? '')}
                    onChange={(event) => setSelectedRevision(Number(event.target.value))}
                    options={revisionList.map((revision) => ({
                      value: String(revision.revision),
                      label: `Revision ${revision.revision}${revision.revision === value.active_revision ? ' (published)' : ''}`,
                    }))}
                  />
                ) : null}
                {editable && value.file_type === 'article' ? (
                  <Button variant="secondary" onClick={openContentEditor}>
                    New revision
                  </Button>
                ) : null}
                {editable && value.file_type !== 'article' ? (
                  <>
                    <input
                      ref={replacementInput}
                      type="file"
                      accept=".pdf,.docx,.txt,.md,.markdown"
                      hidden
                      onChange={(event) =>
                        chooseReplacement(event.target.files?.[0] ?? null)
                      }
                    />
                    <Button
                      variant="secondary"
                      onClick={() => replacementInput.current?.click()}
                      disabled={uploadRevision.isPending}
                    >
                      {uploadRevision.isPending
                        ? 'Uploading…'
                        : 'Upload replacement'}
                    </Button>
                  </>
                ) : null}
                {value.processing_status === 'failed' ||
                value.processing_status === 'ready' ? (
                  <Button
                    variant="ghost"
                    onClick={() => reprocess.mutate()}
                    disabled={reprocess.isPending}
                  >
                    {reprocess.isPending ? 'Queueing…' : 'Reprocess'}
                  </Button>
                ) : null}
              </div>
            </div>
            {preview?.extracted_text ? (
              <Markdown content={preview.extracted_text} />
            ) : (
              <p className="quiet">
                No extracted text is available for this revision. Binary
                documents are processed by the ingestion pipeline.
              </p>
            )}
          </Card>

          <Card>
            <div className="card-header">
              <h2>Revisions</h2>
              <span className="mono quiet">{revisionList.length} stored</span>
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Revision</th>
                    <th scope="col">Status</th>
                    <th scope="col">Words</th>
                    <th scope="col">Embedding</th>
                    <th scope="col">Hash</th>
                    <th scope="col">Created</th>
                    <th scope="col">
                      <span className="sr-only">View</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {revisionList.map((revision) => (
                    <tr key={revision.id}>
                      <td>
                        <strong>{revision.revision}</strong>{' '}
                        {revision.revision === value.active_revision ? (
                          <Badge tone="success">Published</Badge>
                        ) : null}
                      </td>
                      <td>
                        <Badge tone={processingTone(revision.status)}>
                          {titleCase(revision.status)}
                        </Badge>
                        {revision.error_message ? (
                          <p className="quiet table-note">
                            {revision.error_message}
                          </p>
                        ) : null}
                      </td>
                      <td>{revision.word_count ?? '—'}</td>
                      <td className="mono">
                        {revision.embedding_model
                          ? `${revision.embedding_model}/${revision.embedding_dimensions}`
                          : 'not embedded'}
                      </td>
                      <td className="mono">{shortHash(revision.content_hash)}</td>
                      <td>{formatDateTime(revision.created_at)}</td>
                      <td className="table-actions">
                        <Button
                          variant="ghost"
                          onClick={() => setSelectedRevision(revision.revision)}
                        >
                          View
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card>
            <div className="card-header">
              <h2>Release eligibility</h2>
              {canWrite ? (
                <Button variant="secondary" onClick={() => setRuleOpen(true)}>
                  Add rule
                </Button>
              ) : null}
            </div>
            <p className="quiet">
              No rules means the document applies to every release.
            </p>
            {(rules.data ?? []).length === 0 ? (
              <p className="quiet">No release rules. Applies everywhere.</p>
            ) : (
              <ul className="record-list">
                {(rules.data ?? []).map((rule) => (
                  <li key={rule.id} className="inline-record">
                    <span>
                      {rule.is_universal
                        ? 'All releases'
                        : rule.release
                          ? `Only ${releaseName(rule.release)}`
                          : `${releaseName(rule.applies_from_release)} → ${rule.applies_to_release ? releaseName(rule.applies_to_release) : 'and later'}`}
                    </span>
                    {canWrite ? (
                      <Button
                        variant="ghost"
                        onClick={() => deleteRule.mutate(rule.id)}
                      >
                        Remove
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card>
            <div className="card-header">
              <h2>Customer restrictions</h2>
              {canWrite &&
              value.classification === 'customer_visible' ? (
                <Button
                  variant="secondary"
                  onClick={() => setRestrictionOpen(true)}
                  disabled={availableCustomers.length === 0}
                >
                  Restrict to customer
                </Button>
              ) : null}
            </div>
            {value.classification !== 'customer_visible' ? (
              <p className="quiet">
                Internal documents are visible to the whole team and cannot be
                restricted to customers. Change the classification to
                customer-visible first.
              </p>
            ) : (restrictions.data ?? []).length === 0 ? (
              <p className="quiet">
                No restrictions: shared with every customer in this workspace.
              </p>
            ) : (
              <ul className="record-list">
                {(restrictions.data ?? []).map((restriction) => {
                  const customer = customers.data?.find(
                    (row) => row.id === restriction.customer_account,
                  )
                  return (
                    <li key={restriction.id} className="inline-record">
                      <span>{customer?.name ?? 'Unknown customer'}</span>
                      {canWrite ? (
                        <Button
                          variant="ghost"
                          onClick={() =>
                            deleteRestriction.mutate(restriction.id)
                          }
                        >
                          Remove
                        </Button>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            )}
          </Card>
        </div>

        <aside className="stack">
          <Card>
            <h2>Metadata</h2>
            <DefinitionList
              rows={[
                {
                  label: 'Status',
                  value: (
                    <Badge tone={statusTone(value.approval_status)}>
                      {titleCase(value.approval_status)}
                    </Badge>
                  ),
                },
                {
                  label: 'Classification',
                  value:
                    value.classification === 'customer_visible'
                      ? 'Customer visible'
                      : 'Internal only',
                },
                {
                  label: 'Eligible now',
                  value: (
                    <Badge tone={value.is_eligible ? 'success' : 'neutral'}>
                      {value.is_eligible ? 'Yes' : 'No'}
                    </Badge>
                  ),
                },
                {
                  label: 'Processing',
                  value: (
                    <Badge tone={processingTone(value.processing_status)}>
                      {titleCase(value.processing_status)}
                    </Badge>
                  ),
                },
                {
                  label: 'Pages',
                  value: latest?.page_count ?? '—',
                },
                { label: 'Owner', value: value.owner ? shortHash(value.owner) : '—' },
                {
                  label: 'Approved',
                  value: value.approved_at
                    ? formatDateTime(value.approved_at)
                    : 'Not approved',
                },
                { label: 'Expires', value: formatDate(value.expires_at) },
                { label: 'File size', value: formatBytes(value.file_size_bytes) },
                { label: 'Content hash', value: <span className="mono">{shortHash(value.content_hash)}</span> },
                { label: 'Created', value: formatDateTime(value.created_at) },
                { label: 'Updated', value: formatDateTime(value.updated_at) },
              ]}
            />
          </Card>
          {canWrite && value.approval_status !== 'archived' ? (
            <Card>
              <h2>Review decision</h2>
              <p className="quiet">
                Rejection clears the published revision. Archive withdraws the
                document permanently from retrieval.
              </p>
              <div className="button-row">
                <Button
                  variant="secondary"
                  onClick={() => action.mutate('reject')}
                  disabled={action.isPending}
                >
                  Reject
                </Button>
                <Button
                  variant="danger"
                  onClick={() => action.mutate('archive')}
                  disabled={action.isPending}
                >
                  Archive
                </Button>
              </div>
            </Card>
          ) : null}
        </aside>
      </div>

      <DialogShell
        open={editingContent}
        onClose={() => setEditingContent(false)}
        title="New revision"
        description="Revisions are immutable. Approved documents keep serving the last approved revision until the new one is approved."
      >
        {saveContent.isError ? (
          <ErrorBanner message={errorMessage(saveContent.error)} />
        ) : null}
        <form onSubmit={submitContent} className="stack">
          <TextArea
            label="Content"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            error={fieldError(saveContent.error, 'content')}
            hint="Markdown is supported."
            rows={14}
            required
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setEditingContent(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={saveContent.isPending}>
              {saveContent.isPending ? 'Saving…' : 'Create revision'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>

      <DialogShell
        open={ruleOpen}
        onClose={() => setRuleOpen(false)}
        title="Add release rule"
        description="Choose a universal rule, one exact release, or an inclusive order interval."
      >
        {addRule.isError ? (
          <ErrorBanner message={errorMessage(addRule.error)} />
        ) : null}
        <form onSubmit={submitRule} className="stack">
          <Select
            label="Rule type"
            value={ruleForm.mode}
            onChange={(event) =>
              setRuleForm({
                ...ruleForm,
                mode: event.target.value as RuleMode,
              })
            }
            options={[
              { value: 'universal', label: 'All releases' },
              { value: 'exact', label: 'Exact release' },
              { value: 'interval', label: 'Release interval' },
            ]}
          />
          {ruleForm.mode === 'exact' ? (
            <Select
              label="Release"
              value={ruleForm.release}
              onChange={(event) =>
                setRuleForm({ ...ruleForm, release: event.target.value })
              }
              options={releaseOptions}
              placeholder="Select a release"
              error={fieldError(addRule.error, 'release')}
              required
            />
          ) : null}
          {ruleForm.mode === 'interval' ? (
            <div className="form-grid">
              <Select
                label="Applies from"
                value={ruleForm.from}
                onChange={(event) =>
                  setRuleForm({ ...ruleForm, from: event.target.value })
                }
                options={releaseOptions}
                placeholder="Select a release"
                error={fieldError(addRule.error, 'applies_from_release')}
                required
              />
              <Select
                label="Applies to"
                value={ruleForm.to}
                onChange={(event) =>
                  setRuleForm({ ...ruleForm, to: event.target.value })
                }
                options={releaseOptions}
                placeholder="And later"
                error={fieldError(addRule.error, 'applies_to_release')}
              />
            </div>
          ) : null}
          <FormActions>
            <Button variant="ghost" onClick={() => setRuleOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={addRule.isPending}>
              {addRule.isPending ? 'Adding…' : 'Add rule'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>

      <DialogShell
        open={restrictionOpen}
        onClose={() => setRestrictionOpen(false)}
        title="Restrict to a customer"
        description="Once any restriction exists, only the named customers can use this document."
      >
        {addRestriction.isError ? (
          <ErrorBanner message={errorMessage(addRestriction.error)} />
        ) : null}
        <form onSubmit={submitRestriction} className="stack">
          <Select
            label="Customer"
            value={restrictionCustomer}
            onChange={(event) => setRestrictionCustomer(event.target.value)}
            options={availableCustomers.map((customer) => ({
              value: customer.id,
              label: customer.name,
            }))}
            placeholder="Select a customer"
            error={fieldError(addRestriction.error, 'customer_account')}
            required
          />
          <FormActions>
            <Button variant="ghost" onClick={() => setRestrictionOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={addRestriction.isPending || !restrictionCustomer}
            >
              {addRestriction.isPending ? 'Restricting…' : 'Restrict'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}
