export interface Paginated<T> {
  count: number
  next: string | null
  previous: string | null
  results: T[]
}

export interface ApiErrorBody {
  error: {
    code: string
    detail: string
    fields?: Record<string, unknown>
  }
}

export type Role =
  | 'owner'
  | 'administrator'
  | 'knowledge_manager'
  | 'support_agent'

export interface User {
  id: string
  email: string
  first_name: string
  last_name: string
  email_verified_at: string | null
  created_at: string
}

export interface Membership {
  id: string
  user: User
  role: Role
  created_at: string
}

export interface MeResponse {
  user: User
  memberships: Membership[]
}

export interface Organization {
  id: string
  name: string
  slug: string
  subscription_status: string
  is_active: boolean
  created_at: string
  role: Role | null
}

export interface Product {
  id: string
  name: string
  slug: string
  description: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface Release {
  id: string
  product: string
  version: string
  release_order: number
  release_date: string | null
  end_of_support_date: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface SubscriptionPlan {
  id: string
  name: string
  slug: string
  description: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface DeploymentType {
  id: string
  name: string
  slug: string
  description: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface CustomerAccount {
  id: string
  name: string
  external_id: string | null
  notes: string
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface CustomerEnvironment {
  id: string
  customer_account: string
  product: string
  release: string
  subscription_plan: string | null
  deployment_type: string | null
  name: string
  is_primary: boolean
  notes: string
  created_at: string
  updated_at: string
}

export type Classification = 'internal_only' | 'customer_visible'

export type ApprovalStatus =
  | 'draft'
  | 'pending_review'
  | 'approved'
  | 'rejected'
  | 'archived'

export type FileType = 'pdf' | 'docx' | 'txt' | 'markdown' | 'article'

export type ProcessingStatus = 'pending' | 'processing' | 'ready' | 'failed'

export interface KnowledgeDocument {
  id: string
  title: string
  file_type: FileType
  file_size_bytes: number | null
  content_hash: string
  classification: Classification
  approval_status: ApprovalStatus
  approved_by: string | null
  approved_at: string | null
  expires_at: string | null
  revision: number
  active_revision: number | null
  processing_status: ProcessingStatus
  processing_error: string
  processed_at: string | null
  owner: string | null
  requires_reupload: boolean
  legacy_source_id: string | null
  legacy_metadata: Record<string, unknown>
  is_eligible: boolean
  created_at: string
  updated_at: string
}

export interface DocumentRevision {
  id: string
  revision: number
  file: string
  file_size_bytes: number
  content_hash: string
  extracted_text: string | null
  word_count: number | null
  embedding_model: string
  embedding_dimensions: number
  status: string
  error_message: string
  extractor: string
  page_count: number | null
  processed_at: string | null
  created_at: string
}

export interface DocumentStatus {
  document_id: string
  processing_status: ProcessingStatus
  processing_error: string
  revision: number
  active_revision: number | null
  revision_status: string | null
  revision_error: string
  job: {
    id: string
    status: string
    attempts: number
    max_attempts: number
    progress_percent: number
    progress_message: string
    error_message: string
  } | null
}

export interface Evidence {
  chunk_id: string
  document_id: string
  title: string
  revision: number
  text: string
  score: number
  page_number: number | null
  section_title: string | null
  start_offset: number | null
  end_offset: number | null
  classification: Classification
  strategies: string[]
}

export interface KnowledgeSearchResponse {
  query: string
  count: number
  results: Evidence[]
  diagnostics?: Record<string, unknown>
}

export interface ReleaseRule {
  id: string
  document: string
  release: string | null
  applies_from_release: string | null
  applies_to_release: string | null
  is_universal: boolean
  created_at: string
}

export interface CustomerRestriction {
  id: string
  document: string
  customer_account: string
  created_at: string
}

export type CaseStatus =
  | 'open'
  | 'waiting_on_customer'
  | 'resolved'
  | 'closed'

export interface SupportCase {
  id: string
  customer_account: string
  customer_environment: string | null
  agent: string | null
  title: string
  external_ticket_id: string | null
  status: CaseStatus
  message_count: number
  created_at: string
  updated_at: string
}

export interface CaseMessage {
  id: string
  content: string
  author: string | null
  is_customer_visible: boolean
  is_internal: boolean
  created_at: string
}

export type DraftType = 'customer_reply' | 'internal_notes'
export type DraftStatus =
  | 'generating'
  | 'partial'
  | 'complete'
  | 'failed'
  | 'canceled'

export interface DraftCitation {
  citation_number: number
  document_id: string
  document_title: string
  revision_number: number
  page_number: number | null
  section_title: string | null
  relevance_score: number | null
}

export interface DraftClaim {
  id: string
  claim_text: string
  citation_numbers: number[]
  supported: boolean | null
  support_score: number | null
  invalid_citation_numbers: number[]
  start_offset: number
  end_offset: number
}

export interface DraftWarning {
  citation_number: number
  document_id: string
  title: string
  reason: string
}

export interface SupportDraft {
  id: string
  case: string
  version: number
  draft_type: DraftType
  content: string
  is_edited: boolean
  status: DraftStatus
  provider_outcome: string
  error_code: string
  clarifying_questions: string[]
  escalation_needed: boolean
  escalation_reason: string
  generation_model: string | null
  generation_tokens_input: number | null
  generation_tokens_output: number | null
  generation_config: Record<string, unknown>
  retrieval_latency_ms: number | null
  generation_latency_ms: number | null
  citations: DraftCitation[]
  claims: DraftClaim[]
  warnings: DraftWarning[]
  created_by: string
  created_at: string
  updated_at: string
}
