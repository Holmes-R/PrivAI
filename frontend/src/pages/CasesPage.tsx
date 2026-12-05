import {
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import {
  useCases,
  useCase,
  useCaseMessages,
  useAddCaseMessage,
  useCreateCase,
  useDraftFeedback,
  useDrafts,
  useGenerateDraft,
  useSaveDraftAsAnswer,
  useSaveDraftAsMacro,
  useCopyToClipboard,
  useUpdateCase,
  useUpdateDraft,
} from '../hooks/useSupport'
import {
  useCustomers,
  useEnvironments,
} from '../hooks/useCatalog'
import { useOrg } from '../hooks/useSession'
import { errorMessage } from '../lib/api'
import { formatDateTime, titleCase } from '../lib/format'
import type {
  CaseMessage,
  CaseStatus,
  DraftType,
  SupportDraft,
} from '../types'
import {
  Badge,
  Button,
  Card,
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

const STATUS_OPTIONS: Array<{ value: CaseStatus; label: string }> = [
  { value: 'open', label: 'Open' },
  { value: 'waiting_on_customer', label: 'Waiting on customer' },
  { value: 'resolved', label: 'Resolved' },
  { value: 'closed', label: 'Closed' },
]

const FEEDBACK_OPTIONS = [
  { value: 'wrong_version', label: 'Wrong product version' },
  { value: 'missing_evidence', label: 'Missing evidence' },
  { value: 'incorrect_answer', label: 'Incorrect answer' },
  { value: 'outdated_source', label: 'Outdated source' },
  { value: 'tone_preference', label: 'Tone preference' },
]

function statusTone(status: CaseStatus) {
  switch (status) {
    case 'resolved':
      return 'success' as const
    case 'waiting_on_customer':
      return 'warning' as const
    case 'closed':
      return 'neutral' as const
    default:
      return 'info' as const
  }
}

function draftTone(status: SupportDraft['status']) {
  switch (status) {
    case 'complete':
      return 'success' as const
    case 'partial':
      return 'warning' as const
    case 'failed':
      return 'danger' as const
    default:
      return 'info' as const
  }
}

function EnvironmentField({
  orgId,
  customerId,
  value,
  onChange,
}: {
  orgId: string
  customerId: string
  value: string
  onChange: (value: string) => void
}) {
  const environments = useEnvironments(orgId, customerId)
  return (
    <Select
      label="Environment"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      options={(environments.data ?? []).map((environment) => ({
        value: environment.id,
        label: environment.name,
      }))}
      placeholder="No environment"
      hint="The environment pins the case to a product release."
    />
  )
}

export function CasesPage() {
  const { orgId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const navigate = useNavigate()
  const customers = useCustomers(orgId)
  const [status, setStatus] = useState<CaseStatus | ''>('')
  const [search, setSearch] = useState('')
  const [mine, setMine] = useState(false)
  const cases = useCases(orgId, { status, search, mine })
  const createCase = useCreateCase(orgId)
  const [open, setOpen] = useState(false)
  const [title, setTitle] = useState('')
  const [customer, setCustomer] = useState('')
  const [environment, setEnvironment] = useState('')
  const [ticket, setTicket] = useState('')

  if (isLoading || cases.isLoading) {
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

  function submit(event: FormEvent) {
    event.preventDefault()
    createCase.mutate(
      {
        title: title.trim(),
        customer_account: customer,
        customer_environment: environment || undefined,
        external_ticket_id: ticket.trim() || undefined,
      },
      {
        onSuccess: (created) => {
          setOpen(false)
          setTitle('')
          setCustomer('')
          setEnvironment('')
          setTicket('')
          navigate(`/orgs/${orgId}/cases/${created.id}`)
        },
      },
    )
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={organization.name}
        title="Support cases"
        description="Customer context, conversation history and evidence-grounded drafts. Customer replies and internal notes are generated separately."
        actions={
          can('support_agent') ? (
            <Button onClick={() => setOpen(true)} disabled={(customers.data ?? []).length === 0}>
              New case
            </Button>
          ) : null
        }
      />

      <Card>
        <form className="filter-form" onSubmit={(event) => event.preventDefault()}>
          <TextInput
            label="Search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Case title"
          />
          <Select
            label="Status"
            value={status}
            onChange={(event) => setStatus(event.target.value as CaseStatus | '')}
            options={[{ value: '', label: 'All statuses' }, ...STATUS_OPTIONS]}
          />
          <label className="checkbox-field">
            <input
              type="checkbox"
              checked={mine}
              onChange={(event) => setMine(event.target.checked)}
            />
            Only my cases
          </label>
        </form>
      </Card>

      {cases.isError ? (
        <ErrorBanner message={errorMessage(cases.error)} />
      ) : null}

      {(cases.data ?? []).length === 0 ? (
        <EmptyState
          title="No support cases"
          description={
            (customers.data ?? []).length === 0
              ? 'Add a customer account first, then create a case.'
              : 'Create a case to draft a customer reply or internal notes from approved knowledge.'
          }
          action={
            can('support_agent') && (customers.data ?? []).length > 0 ? (
              <Button onClick={() => setOpen(true)}>Create case</Button>
            ) : undefined
          }
        />
      ) : (
        <Card>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Case</th>
                  <th scope="col">Status</th>
                  <th scope="col">Messages</th>
                  <th scope="col">Updated</th>
                </tr>
              </thead>
              <tbody>
                {(cases.data ?? []).map((row) => (
                  <tr key={row.id}>
                    <td>
                      <Link
                        to={`/orgs/${orgId}/cases/${row.id}`}
                        className="record-title"
                      >
                        {row.title}
                      </Link>
                      <p className="mono quiet">
                        {row.external_ticket_id || 'No external ticket'}
                      </p>
                    </td>
                    <td>
                      <Badge tone={statusTone(row.status)}>
                        {titleCase(row.status)}
                      </Badge>
                    </td>
                    <td className="mono">{row.message_count}</td>
                    <td className="quiet">{formatDateTime(row.updated_at)}</td>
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
        title="New support case"
        description="A case needs a customer. The optional environment supplies the product release for eligibility."
      >
        <form onSubmit={submit} className="stack">
          <TextInput
            label="Case title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            required
            maxLength={255}
          />
          <Select
            label="Customer"
            value={customer}
            onChange={(event) => {
              setCustomer(event.target.value)
              setEnvironment('')
            }}
            options={(customers.data ?? []).map((row) => ({
              value: row.id,
              label: row.name,
            }))}
            placeholder="Select a customer"
            required
          />
          {customer ? (
            <EnvironmentField
              orgId={orgId}
              customerId={customer}
              value={environment}
              onChange={setEnvironment}
            />
          ) : null}
          <TextInput
            label="External ticket ID"
            value={ticket}
            onChange={(event) => setTicket(event.target.value)}
            maxLength={100}
            hint="Optional reference to your existing ticketing system."
          />
          {createCase.isError ? (
            <ErrorBanner message={errorMessage(createCase.error)} />
          ) : null}
          <FormActions>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={createCase.isPending || !title.trim() || !customer}
            >
              {createCase.isPending ? 'Creating…' : 'Create case'}
            </Button>
          </FormActions>
        </form>
      </DialogShell>
    </div>
  )
}

function MessageList({ messages }: { messages: CaseMessage[] }) {
  return (
    <ul className="record-list">
      {messages.map((message) => (
        <li key={message.id} className="stack">
          <div className="inline-record">
            <Badge tone={message.is_customer_visible ? 'info' : 'warning'}>
              {message.is_customer_visible ? 'Customer visible' : 'Internal'}
            </Badge>
            <span className="mono quiet">
              {formatDateTime(message.created_at)}
            </span>
          </div>
          <p className="draft-content">{message.content}</p>
        </li>
      ))}
    </ul>
  )
}

function FeedbackForm({
  orgId,
  caseId,
  draftId,
}: {
  orgId: string
  caseId: string
  draftId: string
}) {
  const feedback = useDraftFeedback(orgId, caseId, draftId)
  const [type, setType] = useState('missing_evidence')
  const [comment, setComment] = useState('')
  const [sent, setSent] = useState(false)

  function submit(event: FormEvent) {
    event.preventDefault()
    feedback.mutate(
      { feedback_type: type, comment },
      {
        onSuccess: () => {
          setComment('')
          setSent(true)
        },
      },
    )
  }

  return (
    <form onSubmit={submit} className="stack">
      <div className="filter-form">
        <Select
          label="Feedback category"
          value={type}
          onChange={(event) => setType(event.target.value)}
          options={FEEDBACK_OPTIONS}
        />
        <TextInput
          label="Comment"
          value={comment}
          onChange={(event) => setComment(event.target.value)}
          required
          maxLength={2000}
          placeholder="What was wrong or missing?"
        />
      </div>
      {feedback.isError ? (
        <ErrorBanner message={errorMessage(feedback.error)} />
      ) : null}
      {sent ? (
        <InfoBanner tone="success">Feedback recorded for review.</InfoBanner>
      ) : null}
      <FormActions>
        <Button
          type="submit"
          variant="secondary"
          disabled={feedback.isPending || comment.trim().length < 3}
        >
          {feedback.isPending ? 'Sending…' : 'Send feedback'}
        </Button>
      </FormActions>
    </form>
  )
}

function DraftActions({
  orgId,
  caseId,
  draft,
}: {
  orgId: string
  caseId: string
  draft: SupportDraft
}) {
  const copy = useCopyToClipboard()
  const saveAnswer = useSaveDraftAsAnswer(orgId, caseId)
  const saveMacro = useSaveDraftAsMacro(orgId, caseId)
  const [action, setAction] = useState<'answer' | 'macro' | null>(null)
  const [title, setTitle] = useState('')
  const [pattern, setPattern] = useState('')
  const [shortcode, setShortcode] = useState('')
  const [copied, setCopied] = useState(false)
  const [saved, setSaved] = useState('')

  async function handleCopy() {
    await copy(draft.content)
    setCopied(true)
  }

  function submitAnswer(event: FormEvent) {
    event.preventDefault()
    saveAnswer.mutate(
      {
        draft: draft.id,
        title: title.trim(),
        question_pattern: pattern.trim() || undefined,
      },
      {
        onSuccess: () => {
          setAction(null)
          setSaved('Saved answer created.')
        },
      },
    )
  }

  function submitMacro(event: FormEvent) {
    event.preventDefault()
    saveMacro.mutate(
      {
        draft: draft.id,
        shortcode: shortcode.trim(),
        title: title.trim(),
      },
      {
        onSuccess: () => {
          setAction(null)
          setSaved('Macro created.')
        },
      },
    )
  }

  return (
    <div className="stack">
      <div className="button-row">
        <Button variant="secondary" onClick={handleCopy}>
          {copied ? 'Copied' : 'Copy'}
        </Button>
        <a
          className="btn btn-ghost"
          href={`/api/v2/organizations/${orgId}/cases/${caseId}/drafts/${draft.id}/export/`}
          download
        >
          Export text
        </a>
        <Button variant="ghost" onClick={() => setAction('answer')}>
          Save as answer
        </Button>
        <Button variant="ghost" onClick={() => setAction('macro')}>
          Save as macro
        </Button>
      </div>
      {saved ? <InfoBanner tone="success">{saved}</InfoBanner> : null}
      {action === 'answer' ? (
        <form onSubmit={submitAnswer} className="stack">
          <TextInput
            label="Saved answer title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            required
            maxLength={255}
          />
          <TextInput
            label="Question pattern"
            value={pattern}
            onChange={(event) => setPattern(event.target.value)}
            placeholder="How do I reset the widget?"
          />
          {saveAnswer.isError ? (
            <ErrorBanner message={errorMessage(saveAnswer.error)} />
          ) : null}
          <FormActions>
            <Button variant="ghost" onClick={() => setAction(null)}>
              Cancel
            </Button>
            <Button type="submit" disabled={saveAnswer.isPending || !title.trim()}>
              Save answer
            </Button>
          </FormActions>
        </form>
      ) : null}
      {action === 'macro' ? (
        <form onSubmit={submitMacro} className="stack">
          <TextInput
            label="Shortcode"
            value={shortcode}
            onChange={(event) => setShortcode(event.target.value.toLowerCase())}
            required
            maxLength={60}
            placeholder="widget-reset"
          />
          <TextInput
            label="Macro title"
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            required
            maxLength={255}
          />
          {saveMacro.isError ? (
            <ErrorBanner message={errorMessage(saveMacro.error)} />
          ) : null}
          <FormActions>
            <Button variant="ghost" onClick={() => setAction(null)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={saveMacro.isPending || !shortcode.trim() || !title.trim()}
            >
              Save macro
            </Button>
          </FormActions>
        </form>
      ) : null}
    </div>
  )
}

function DraftCard({
  orgId,
  caseId,
  draft,
}: {
  orgId: string
  caseId: string
  draft: SupportDraft
}) {
  const update = useUpdateDraft(orgId, caseId, draft.id)
  const [editing, setEditing] = useState(false)
  const [content, setContent] = useState(draft.content)

  function save(event: FormEvent) {
    event.preventDefault()
    update.mutate(content, { onSuccess: () => setEditing(false) })
  }

  return (
    <Card>
      <div className="card-header">
        <h2>
          {draft.draft_type === 'customer_reply'
            ? 'Customer reply'
            : 'Internal notes'}{' '}
          <span className="mono quiet">v{draft.version}</span>
        </h2>
        <div className="button-row">
          <Badge tone={draftTone(draft.status)}>{titleCase(draft.status)}</Badge>
          <Badge tone="neutral">
            {draft.draft_type === 'customer_reply' ? 'Customer' : 'Internal'}
          </Badge>
        </div>
      </div>

      {draft.warnings.length > 0 ? (
        <InfoBanner tone="warning">
          This draft depends on knowledge that changed or was withdrawn:{' '}
          {draft.warnings
            .map(
              (warning) =>
                `[${warning.citation_number}] ${warning.title} (${warning.reason})`,
            )
            .join('; ')}
          . Review before sending.
        </InfoBanner>
      ) : null}

      {draft.escalation_needed ? (
        <InfoBanner tone="warning">
          Escalation or clarification needed
          {draft.escalation_reason ? `: ${draft.escalation_reason}` : '.'}
        </InfoBanner>
      ) : null}

      {draft.error_code ? (
        <InfoBanner tone="warning">
          Generation outcome: {draft.error_code}. You can edit the draft or
          generate another version.
        </InfoBanner>
      ) : null}

      {editing ? (
        <form onSubmit={save} className="stack">
          <TextArea
            label="Draft text"
            value={content}
            onChange={(event) => setContent(event.target.value)}
            rows={10}
            required
          />
          {update.isError ? (
            <ErrorBanner message={errorMessage(update.error)} />
          ) : null}
          <FormActions>
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={update.isPending || !content.trim()}>
              Save edit
            </Button>
          </FormActions>
        </form>
      ) : (
        <>
          <div className="draft-content">{draft.content || 'No output yet.'}</div>
          <div className="button-row">
            <Button variant="ghost" onClick={() => setEditing(true)}>
              Edit
            </Button>
            {draft.is_edited ? <Badge tone="info">Edited</Badge> : null}
          </div>
        </>
      )}

      {draft.clarifying_questions.length > 0 ? (
        <div className="stack">
          <h3>Clarifying questions</h3>
          <ul>
            {draft.clarifying_questions.map((question) => (
              <li key={question}>{question}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {draft.claims.length > 0 ? (
        <div className="stack">
          <h3>Claims and support check</h3>
          <ul className="record-list">
            {draft.claims.map((claim) => (
              <li key={claim.id} className="stack">
                <div className="inline-record">
                  <span>{claim.claim_text}</span>
                  <Badge tone={claim.supported ? 'success' : 'warning'}>
                    {claim.supported ? 'Lexically supported' : 'Review needed'}
                  </Badge>
                </div>
                <span className="mono quiet">
                  citations{' '}
                  {claim.citation_numbers.length
                    ? claim.citation_numbers.join(', ')
                    : 'none'}
                  {claim.support_score !== null
                    ? ` · overlap ${claim.support_score}`
                    : ''}
                  {claim.invalid_citation_numbers.length
                    ? ` · invalid ${claim.invalid_citation_numbers.join(', ')}`
                    : ''}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {draft.citations.length > 0 ? (
        <div className="stack">
          <h3>Sources</h3>
          <ul className="record-list">
            {draft.citations.map((citation) => (
              <li key={citation.citation_number} className="inline-record">
                <span>
                  [{citation.citation_number}]{' '}
                  <Link
                    to={`/orgs/${orgId}/knowledge/${citation.document_id}`}
                    className="record-title"
                  >
                    {citation.document_title}
                  </Link>
                </span>
                <span className="mono quiet">
                  revision {citation.revision_number}
                  {citation.page_number ? ` · p${citation.page_number}` : ''}
                  {citation.section_title ? ` · ${citation.section_title}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      <DefinitionRow
        label="Provider"
        value={`${draft.generation_model || 'unknown'} · ${
          draft.generation_tokens_input ?? 0
        } in / ${draft.generation_tokens_output ?? 0} out · ${
          draft.generation_latency_ms ?? 0
        } ms`}
      />
      <DraftActions orgId={orgId} caseId={caseId} draft={draft} />
      <FeedbackForm orgId={orgId} caseId={caseId} draftId={draft.id} />
    </Card>
  )
}

function DefinitionRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <p className="quiet">
      <span className="mono">{label}</span> {value}
    </p>
  )
}

export function CaseDetailPage() {
  const { orgId = '', caseId = '' } = useParams()
  const { organization, can, isLoading } = useOrg(orgId)
  const supportCase = useCase(orgId, caseId)
  const messages = useCaseMessages(orgId, caseId)
  const drafts = useDrafts(orgId, caseId)
  const addMessage = useAddCaseMessage(orgId, caseId)
  const updateCase = useUpdateCase(orgId, caseId)
  const generate = useGenerateDraft(orgId, caseId)
  const [message, setMessage] = useState('')
  const [visible, setVisible] = useState(true)
  const [question, setQuestion] = useState('')
  const keys = useRef<Record<string, string>>({})
  const [notice, setNotice] = useState('')

  const latestCustomerMessage = useMemo(
    () =>
      [...(messages.data ?? [])]
        .reverse()
        .find((row) => row.is_customer_visible)?.content ?? '',
    [messages.data],
  )

  if (isLoading || supportCase.isLoading || messages.isLoading || drafts.isLoading) {
    return <LoadingPage />
  }
  if (!organization || !supportCase.data) {
    return (
      <EmptyState
        title="Case not found"
        description="This case does not exist in your workspace."
        action={<Link to={`/orgs/${orgId}/cases`}>Back to cases</Link>}
      />
    )
  }

  const current = supportCase.data

  function submitMessage(event: FormEvent) {
    event.preventDefault()
    addMessage.mutate(
      { content: message, is_customer_visible: visible },
      {
        onSuccess: () => {
          setMessage('')
          setNotice('Message added.')
        },
      },
    )
  }

  function generateDraft(type: DraftType) {
    const key =
      keys.current[type] ??
      (typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `${type}-${Date.now()}`)
    keys.current[type] = key
    generate.mutate(
      {
        draft_type: type,
        question: question.trim() || undefined,
        idempotencyKey: key,
      },
      {
        onSuccess: () => {
          delete keys.current[type]
          setNotice(
            type === 'customer_reply'
              ? 'Customer reply generated.'
              : 'Internal notes generated.',
          )
        },
      },
    )
  }

  return (
    <div className="page">
      <PageHeader
        eyebrow={
          <Link to={`/orgs/${orgId}/cases`}>Support cases</Link>
        }
        title={current.title}
        description={
          current.external_ticket_id
            ? `External ticket ${current.external_ticket_id}`
            : 'No external ticket reference'
        }
        actions={
          can('support_agent') ? (
            <Select
              label="Status"
              value={current.status}
              onChange={(event) =>
                updateCase.mutate({ status: event.target.value as CaseStatus })
              }
              options={STATUS_OPTIONS}
            />
          ) : (
            <Badge tone={statusTone(current.status)}>
              {titleCase(current.status)}
            </Badge>
          )
        }
      />

      {notice ? <InfoBanner tone="success">{notice}</InfoBanner> : null}

      <div className="grid-two">
        <Card>
          <div className="card-header">
            <h2>Conversation</h2>
            <Badge tone="neutral">{messages.data?.length ?? 0} messages</Badge>
          </div>
          {(messages.data ?? []).length === 0 ? (
            <p className="quiet">No messages yet.</p>
          ) : (
            <MessageList messages={messages.data ?? []} />
          )}
          {can('support_agent') ? (
            <form onSubmit={submitMessage} className="stack">
              <TextArea
                label="Add message"
                value={message}
                onChange={(event) => setMessage(event.target.value)}
                rows={4}
                required
                placeholder="Paste the customer message or add an internal note."
              />
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={visible}
                  onChange={(event) => setVisible(event.target.checked)}
                />
                Customer visible
              </label>
              {addMessage.isError ? (
                <ErrorBanner message={errorMessage(addMessage.error)} />
              ) : null}
              <FormActions>
                <Button
                  type="submit"
                  variant="secondary"
                  disabled={addMessage.isPending || !message.trim()}
                >
                  {addMessage.isPending ? 'Adding…' : 'Add message'}
                </Button>
              </FormActions>
            </form>
          ) : null}
        </Card>

        <Card>
          <div className="card-header">
            <h2>Draft from approved knowledge</h2>
          </div>
          <p className="quiet">
            Customer replies use only customer-visible evidence and
            customer-visible history. Internal notes may use internal evidence
            and the full case history.
          </p>
          {latestCustomerMessage ? (
            <p className="quiet">
              Customer question: <strong>{latestCustomerMessage}</strong>
            </p>
          ) : null}
          <TextArea
            label="Question to retrieve for"
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            rows={3}
            placeholder="Leave blank to use the latest customer-visible message."
          />
          {generate.isError ? (
            <ErrorBanner message={errorMessage(generate.error)} />
          ) : null}
          <div className="button-row">
            <Button
              onClick={() => generateDraft('customer_reply')}
              disabled={generate.isPending}
            >
              {generate.isPending ? 'Generating…' : 'Generate customer reply'}
            </Button>
            <Button
              variant="secondary"
              onClick={() => generateDraft('internal_notes')}
              disabled={generate.isPending}
            >
              Generate internal notes
            </Button>
          </div>
        </Card>
      </div>

      <h2>Drafts</h2>
      {(drafts.data ?? []).length === 0 ? (
        <EmptyState
          title="No drafts yet"
          description="Generate a customer reply or internal notes. Each call is stored as a new version."
        />
      ) : (
        <div className="stack">
          {(drafts.data ?? []).map((draft) => (
            <DraftCard
              key={draft.id}
              orgId={orgId}
              caseId={caseId}
              draft={draft}
            />
          ))}
        </div>
      )}
    </div>
  )
}
