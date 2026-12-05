# PrivAI B2B SaaS Platform - New Schema Design
# Generated: 2026-12-04

## 1. ORGANIZATIONS (TENANT BOUNDARY)

**Organization**
- id (PK, UUID)
- name (varchar 120)
- slug (varchar 60, unique)
- created_at (timestamp)
- updated_at (timestamp)
- is_active (boolean, default True)
- subscription_status (varchar 20: trial/active/past_due/canceled)
- trial_ends_at (timestamp, nullable)
- stripe_customer_id (varchar 100, nullable, unique)

## 2. USERS & AUTHENTICATION

**User** (extends Django AbstractBaseUser)
- id (PK, UUID)
- email (varchar 255, unique)
- password (varchar 128, hashed with argon2)
- first_name (varchar 50)
- last_name (varchar 50)
- is_active (boolean, default False - requires email verification)
- is_staff (boolean, default False)
- email_verified_at (timestamp, nullable)
- created_at (timestamp)
- updated_at (timestamp)

**EmailVerification**
- id (PK, UUID)
- user_id (FK User)
- token (varchar 64, unique)
- created_at (timestamp)
- expires_at (timestamp)
- verified_at (timestamp, nullable)

**PasswordResetToken**
- id (PK, UUID)
- user_id (FK User)
- token (varchar 64, unique)
- created_at (timestamp)
- expires_at (timestamp)
- used_at (timestamp, nullable)

**LoginAttempt**
- id (PK, bigserial)
- email (varchar 255, indexed)
- ip_address (inet)
- user_agent (text)
- successful (boolean)
- created_at (timestamp)
- Index: (email, created_at) for brute-force detection

## 3. ORGANIZATION MEMBERSHIP & ROLES

**Membership**
- id (PK, UUID)
- organization_id (FK Organization)
- user_id (FK User)
- role (varchar 20: owner/administrator/knowledge_manager/support_agent)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, user_id)

**OrganizationInvitation**
- id (PK, UUID)
- organization_id (FK Organization)
- email (varchar 255)
- role (varchar 20)
- token (varchar 64, unique)
- invited_by_id (FK User)
- accepted_by_id (FK User, nullable)
- accepted_at (timestamp, nullable)
- created_at (timestamp)
- expires_at (timestamp)
- Unique: (organization_id, email) where accepted_at IS NULL

## 4. PRODUCT CATALOG

**Product**
- id (PK, UUID)
- organization_id (FK Organization)
- name (varchar 120)
- slug (varchar 60)
- description (text)
- is_active (boolean, default True)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, slug)

**Release**
- id (PK, UUID)
- product_id (FK Product)
- version (varchar 50) - display version
- release_order (integer) - explicit ordering
- release_date (date, nullable)
- end_of_support_date (date, nullable)
- is_active (boolean, default True)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (product_id, version)
- Unique: (product_id, release_order)
- Index: (product_id, release_order)

**SubscriptionPlan**
- id (PK, UUID)
- organization_id (FK Organization)
- name (varchar 60)
- slug (varchar 60)
- description (text)
- is_active (boolean, default True)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, slug)

**DeploymentType**
- id (PK, UUID)
- organization_id (FK Organization)
- name (varchar 60)
- slug (varchar 60)
- description (text)
- is_active (boolean, default True)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, slug)

## 5. CUSTOMER ACCOUNTS

**CustomerAccount**
- id (PK, UUID)
- organization_id (FK Organization)
- name (varchar 120)
- external_id (varchar 100, nullable) - customer's reference
- notes (text)
- is_active (boolean, default True)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, external_id) where external_id IS NOT NULL

**CustomerEnvironment**
- id (PK, UUID)
- customer_account_id (FK CustomerAccount)
- product_id (FK Product)
- release_id (FK Release)
- subscription_plan_id (FK SubscriptionPlan, nullable)
- deployment_type_id (FK DeploymentType, nullable)
- name (varchar 60) - e.g., "Production", "Staging"
- is_primary (boolean, default False)
- notes (text)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (customer_account_id, name)

## 6. KNOWLEDGE DOCUMENTS

**KnowledgeDocument**
- id (PK, UUID)
- organization_id (FK Organization)
- owner_id (FK User)
- title (varchar 255)
- file (varchar 255, nullable) - path to original file
- file_type (varchar 20: pdf/docx/txt/markdown/article)
- file_size_bytes (bigint, nullable)
- content_hash (varchar 64)
- classification (varchar 20: internal_only/customer_visible)
- approval_status (varchar 20: draft/pending_review/approved/rejected/archived)
- approved_by_id (FK User, nullable)
- approved_at (timestamp, nullable)
- expires_at (timestamp, nullable)
- revision (integer, default 1)
- active_revision (integer, nullable)
- created_at (timestamp)
- updated_at (timestamp)
- legacy_source_id (varchar 100, nullable) - old-database id for retry-safe import
- requires_reupload (boolean, default false) - original missing/unreadable
- legacy_metadata (json) - non-authoritative provenance only
- Index: (organization_id, approval_status, expires_at)
- Index: (organization_id, classification, approval_status)
- Unique: (organization_id, legacy_source_id) where legacy_source_id is not null

**KnowledgeDocumentRelease**
- id (PK, UUID)
- document_id (FK KnowledgeDocument)
- release_id (FK Release, nullable) - exact release rule
- applies_from_release_id (FK Release, nullable) - interval start (inclusive)
- applies_to_release_id (FK Release, nullable) - interval end (inclusive, same product)
- is_universal (boolean) - applies to every release
- created_at (timestamp)
- Unique: (document_id, release_id) where release_id IS NOT NULL
- Check: (release_id IS NOT NULL) OR (applies_from_release_id IS NOT NULL) OR is_universal
- No rows at all means the document is not release-scoped and applies everywhere

**KnowledgeCustomerRestriction**
- id (PK, UUID)
- document_id (FK KnowledgeDocument)
- customer_account_id (FK CustomerAccount)
- created_at (timestamp)
- Unique: (document_id, customer_account_id)

**DocumentRevision**
- id (PK, UUID)
- document_id (FK KnowledgeDocument)
- revision (integer)
- file (varchar 255)
- file_size_bytes (bigint)
- content_hash (varchar 64)
- extracted_text (text, nullable)
- word_count (integer, nullable)
- embedding_model (varchar 60)
- embedding_dimensions (integer)
- created_at (timestamp)
- Unique: (document_id, revision)

**DocumentChunk**
- id (PK, UUID)
- revision_id (FK DocumentRevision)
- chunk_index (integer)
- chunk_id (varchar 100) - deterministic ID for citations
- text (text)
- embedding (vector(1536)) - pgvector
- page_number (integer, nullable)
- section_title (varchar 255, nullable)
- start_offset (integer, nullable)
- end_offset (integer, nullable)
- metadata (jsonb)
- created_at (timestamp)
- Unique: (revision_id, chunk_index)
- Index: vector_cosine_ops on embedding for vector search
- Index: GIN on to_tsvector('english', text) for full-text search

## 7. SUPPORT CASES & DRAFTS

**SupportCase**
- id (PK, UUID)
- organization_id (FK Organization)
- agent_id (FK User)
- customer_account_id (FK CustomerAccount)
- customer_environment_id (FK CustomerEnvironment, nullable)
- title (varchar 255)
- external_ticket_id (varchar 100, nullable)
- status (varchar 20: open/waiting_on_customer/resolved/closed)
- created_at (timestamp)
- updated_at (timestamp)
- Index: (organization_id, status, updated_at)
- Index: (agent_id, status)

**CaseMessage**
- id (PK, UUID)
- case_id (FK SupportCase)
- author_id (FK User, nullable) - null for customer messages
- content (text)
- is_customer_visible (boolean)
- created_at (timestamp)
- Index: (case_id, created_at)

**Draft**
- id (PK, UUID)
- case_id (FK SupportCase)
- version (integer)
- idempotency_key (varchar 64, nullable, unique)
- draft_type (varchar 20: customer_reply/internal_note)
- content (text)
- is_edited (boolean, default False)
- generation_model (varchar 60, nullable)
- generation_tokens_input (integer, nullable)
- generation_tokens_output (integer, nullable)
- generation_cost_usd (decimal 10,6, nullable)
- retrieval_latency_ms (integer, nullable)
- generation_latency_ms (integer, nullable)
- status (varchar 20: generating/partial/complete/failed/canceled)
- created_by_id (FK User)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (case_id, version)
- Index: (case_id, created_at)

**DraftCitation**
- id (PK, UUID)
- draft_id (FK Draft)
- document_id (FK KnowledgeDocument)
- revision_id (FK DocumentRevision)
- chunk_id (FK DocumentChunk)
- citation_number (integer)
- relevance_score (float, nullable)
- created_at (timestamp)
- Unique: (draft_id, citation_number)

**DraftClaim**
- id (PK, UUID)
- draft_id (FK Draft)
- claim_text (text)
- citation_numbers (integer[])
- start_offset (integer)
- end_offset (integer)
- created_at (timestamp)

## 8. SAVED ANSWERS & MACROS

**SavedAnswer**
- id (PK, UUID)
- organization_id (FK Organization)
- title (varchar 255)
- question_pattern (text)
- answer_template (text)
- notes (text)
- created_by_id (FK User)
- last_reviewed_by_id (FK User, nullable)
- last_reviewed_at (timestamp, nullable)
- review_status (varchar 20: current/needs_review/outdated)
- created_at (timestamp)
- updated_at (timestamp)
- Index: (organization_id, review_status)

**SavedAnswerDependency**
- id (PK, UUID)
- saved_answer_id (FK SavedAnswer)
- document_id (FK KnowledgeDocument)
- revision_id (FK DocumentRevision)
- chunk_id (FK DocumentChunk, nullable)
- created_at (timestamp)
- Unique: (saved_answer_id, chunk_id) where chunk_id IS NOT NULL

**Macro**
- id (PK, UUID)
- organization_id (FK Organization)
- shortcode (varchar 60)
- title (varchar 255)
- content (text)
- created_by_id (FK User)
- last_reviewed_by_id (FK User, nullable)
- last_reviewed_at (timestamp, nullable)
- review_status (varchar 20: current/needs_review/outdated)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (organization_id, shortcode)

**MacroDependency**
- id (PK, UUID)
- macro_id (FK Macro)
- document_id (FK KnowledgeDocument)
- revision_id (FK DocumentRevision)
- chunk_id (FK DocumentChunk, nullable)
- created_at (timestamp)
- Unique: (macro_id, chunk_id) where chunk_id IS NOT NULL

## 9. KNOWLEDGE CHANGE IMPACT

**ChangeImpactReview**
- id (PK, UUID)
- organization_id (FK Organization)
- document_id (FK KnowledgeDocument)
- old_revision_id (FK DocumentRevision)
- new_revision_id (FK DocumentRevision)
- status (varchar 20: pending/in_review/completed/dismissed)
- assigned_to_id (FK User, nullable)
- reviewed_by_id (FK User, nullable)
- decision (varchar 20: revalidated/regenerated/replaced/retired, nullable)
- notes (text)
- created_at (timestamp)
- completed_at (timestamp, nullable)
- Index: (organization_id, status, created_at)
- Index: (assigned_to_id, status)

**ChangeImpactItem**
- id (PK, UUID)
- review_id (FK ChangeImpactReview)
- content_type (varchar 20: saved_answer/macro/draft)
- object_id (UUID)
- status (varchar 20: pending/reviewed/regenerated/kept/retired)
- notes (text)
- created_at (timestamp)
- updated_at (timestamp)

## 10. KNOWLEDGE GAPS & FEEDBACK

**KnowledgeGap**
- id (PK, UUID)
- organization_id (FK Organization)
- title (varchar 255)
- description (text)
- question_patterns (text[])
- affected_product_id (FK Product, nullable)
- affected_releases (UUID[]) - Release IDs
- status (varchar 20: identified/assigned/in_progress/resolved/wont_fix)
- assigned_to_id (FK User, nullable)
- resolved_by_document_id (FK KnowledgeDocument, nullable)
- created_by_id (FK User)
- created_at (timestamp)
- resolved_at (timestamp, nullable)
- Index: (organization_id, status)

**AgentFeedback**
- id (PK, UUID)
- draft_id (FK Draft)
- agent_id (FK User)
- feedback_type (varchar 30: wrong_version/missing_evidence/incorrect_answer/outdated_source/tone_preference)
- comment (text)
- knowledge_gap_id (FK KnowledgeGap, nullable)
- created_at (timestamp)
- Index: (draft_id)

## 11. CUSTOMER PORTAL

**CustomerPortalUser**
- id (PK, UUID)
- customer_account_id (FK CustomerAccount)
- email (varchar 255)
- password (varchar 128, hashed with argon2)
- first_name (varchar 50)
- last_name (varchar 50)
- is_active (boolean, default False)
- email_verified_at (timestamp, nullable)
- created_at (timestamp)
- updated_at (timestamp)
- Unique: (customer_account_id, email)

**CustomerPortalSession**
- id (PK, UUID)
- portal_user_id (FK CustomerPortalUser)
- token (varchar 64, unique)
- ip_address (inet)
- user_agent (text)
- created_at (timestamp)
- expires_at (timestamp)

## 12. TROUBLESHOOTING PLAYBOOKS

**Playbook**
- id (PK, UUID)
- organization_id (FK Organization)
- title (varchar 255)
- description (text)
- product_id (FK Product, nullable)
- release_id (FK Release, nullable)
- version (integer, default 1)
- approval_status (varchar 20: draft/approved/archived)
- approved_by_id (FK User, nullable)
- approved_at (timestamp, nullable)
- created_at (timestamp)
- updated_at (timestamp)

**PlaybookStep**
- id (PK, UUID)
- playbook_id (FK Playbook)
- step_number (integer)
- title (varchar 255)
- instruction (text)
- required_observation (text, nullable)
- branch_condition (text, nullable)
- next_step_on_success_id (FK PlaybookStep, nullable)
- next_step_on_failure_id (FK PlaybookStep, nullable)
- escalation_on_failure (boolean, default False)
- document_id (FK KnowledgeDocument, nullable)
- created_at (timestamp)
- Unique: (playbook_id, step_number)

**PlaybookExecution**
- id (PK, UUID)
- case_id (FK SupportCase)
- playbook_id (FK Playbook)
- current_step_id (FK PlaybookStep, nullable)
- status (varchar 20: in_progress/completed/escalated/abandoned)
- started_by_id (FK User)
- started_at (timestamp)
- completed_at (timestamp, nullable)

**PlaybookStepObservation**
- id (PK, UUID)
- execution_id (FK PlaybookExecution)
- step_id (FK PlaybookStep)
- observation (text)
- branch_taken (varchar 20: success/failure, nullable)
- recorded_by_id (FK User)
- recorded_at (timestamp)

## 13. DURABLE JOB QUEUE

**Job**
- id (PK, UUID)
- organization_id (FK Organization)
- job_type (varchar 60: ingest_document/extract_text/generate_embeddings/cleanup_file/cleanup_index)
- payload (jsonb)
- priority (integer, default 0)
- status (varchar 20: queued/claimed/running/succeeded/failed/canceled)
- attempts (integer, default 0)
- max_attempts (integer, default 3)
- lease_until (timestamp, nullable)
- claim_token (UUID, nullable)
- heartbeat_at (timestamp, nullable)
- progress_percent (integer, default 0)
- progress_message (text)
- error_message (text, nullable)
- result (jsonb, nullable)
- created_at (timestamp)
- started_at (timestamp, nullable)
- finished_at (timestamp, nullable)
- Index: (status, priority, created_at) for queue polling with SKIP LOCKED
- Index: (organization_id, job_type, status)
- Index: (lease_until) where status = 'claimed' for lease recovery

## 14. BILLING & USAGE

**Subscription**
- id (PK, UUID)
- organization_id (FK Organization, unique)
- stripe_subscription_id (varchar 100, unique)
- stripe_price_id (varchar 100)
- status (varchar 20: trial/active/past_due/canceled/incomplete)
- current_period_start (timestamp)
- current_period_end (timestamp)
- cancel_at_period_end (boolean, default False)
- trial_end (timestamp, nullable)
- created_at (timestamp)
- updated_at (timestamp)

**PlanLimits**
- id (PK, UUID)
- subscription_id (FK Subscription, unique)
- max_agent_seats (integer)
- max_storage_bytes (bigint)
- max_documents (integer)
- monthly_generation_allowance (integer)
- created_at (timestamp)
- updated_at (timestamp)

**UsageRecord**
- id (PK, UUID)
- organization_id (FK Organization)
- record_date (date)
- metric (varchar 60: active_agents/storage_bytes/documents/generations)
- value (bigint)
- created_at (timestamp)
- Unique: (organization_id, record_date, metric)
- Index: (organization_id, record_date)

**GenerationUsage**
- id (PK, UUID)
- organization_id (FK Organization)
- draft_id (FK Draft, nullable)
- user_id (FK User)
- tokens_input (integer)
- tokens_output (integer)
- cost_usd (decimal 10,6)
- created_at (timestamp)
- Index: (organization_id, created_at)

**StripeWebhookEvent**
- id (PK, UUID)
- stripe_event_id (varchar 100, unique)
- event_type (varchar 100)
- payload (jsonb)
- processed (boolean, default False)
- processed_at (timestamp, nullable)
- error_message (text, nullable)
- created_at (timestamp)
- Index: (processed, created_at)

## 15. AUDIT & OPERATIONS

**AuditLog**
- id (PK, UUID)
- organization_id (FK Organization)
- user_id (FK User, nullable)
- action (varchar 100)
- resource_type (varchar 60)
- resource_id (UUID, nullable)
- changes (jsonb, nullable)
- ip_address (inet, nullable)
- user_agent (text, nullable)
- created_at (timestamp)
- Index: (organization_id, created_at)
- Index: (resource_type, resource_id, created_at)

**OperationalMetric**
- id (PK, bigserial)
- metric_name (varchar 100)
- metric_type (varchar 20: counter/gauge/histogram)
- value (float)
- labels (jsonb)
- recorded_at (timestamp)
- Index: (metric_name, recorded_at)

## 16. LEGACY MIGRATION

**MigrationRun**
- id (PK, UUID)
- mode (varchar 20: dry_run/apply)
- status (varchar 20: running/completed/failed)
- source_alias (varchar 60)
- started_at / finished_at (timestamp)
- counts (jsonb), report (jsonb)
- error_message (text)
- Ordering: -started_at

**LegacyRecordMap**
- id (PK, bigserial)
- source_alias (varchar 60)
- entity_type (varchar 40)
- legacy_id (varchar 100)
- new_id (UUID, nullable)
- checksum (varchar 64)
- created_at / updated_at
- Unique: (source_alias, entity_type, legacy_id)
- Index: (entity_type, new_id)

**LegacyConversation** (historical archive, never used as evidence)
- id (PK, UUID)
- source_alias (varchar 60)
- legacy_source_id (varchar 100)
- source_kind (varchar 20: chat_history/global_question)
- organization_id (FK Organization, nullable)
- user_id (FK User, nullable)
- document_id (FK KnowledgeDocument, nullable)
- question (text), answer (text)
- legacy_sources (jsonb)
- citation_status (varchar 20: unverified)
- needs_review (boolean)
- legacy_created_at / imported_at
- Unique: (source_alias, source_kind, legacy_source_id)
- Index: (organization_id, legacy_created_at)

**LegacyQualityReport** (historical archive, never used as evidence)
- id (PK, UUID)
- source_alias (varchar 60)
- legacy_source_id (varchar 100)
- organization_id (FK Organization, nullable)
- document_id (FK KnowledgeDocument, nullable)
- user_id (FK User, nullable)
- reason (text)
- legacy_revision (integer, nullable)
- legacy_chunk_id (varchar 255)
- resolved (boolean)
- needs_review (boolean)
- legacy_created_at / imported_at
- Unique: (source_alias, legacy_source_id)
- Index: (organization_id, resolved)
