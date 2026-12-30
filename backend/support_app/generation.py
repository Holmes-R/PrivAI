"""Draft generation workflow with citation validation.

The workflow deliberately keeps the database transaction separate from the
provider call: a draft row is created first, the provider runs outside any
transaction, and the terminal result is written afterwards. A crash therefore
leaves a visible ``generating`` draft that the recovery command can settle
instead of an invisible request that may have incurred cost.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from billing_app import services as billing_services
from billing_app.models import QuotaReservation
from knowledge_app.eligibility import eligible_documents
from knowledge_app.models import DocumentChunk, KnowledgeDocument
from knowledge_app.retrieval import search_knowledge

from .models import CaseMessage, Draft, DraftCitation, DraftClaim, SupportCase
from .providers import (
    CUSTOMER_REPLY,
    EvidenceInput,
    GenerationError,
    GenerationInput,
    HistoryMessage,
    get_generator,
)

TOKEN_RE = re.compile(r'[a-zA-Z0-9_]{2,}')
STOPWORDS = {
    'the', 'and', 'for', 'are', 'but', 'not', 'you', 'your', 'with', 'this',
    'that', 'from', 'have', 'has', 'was', 'were', 'will', 'can', 'should',
    'would', 'could', 'into', 'then', 'than', 'when', 'what', 'which', 'who',
    'how', 'why', 'all', 'any', 'our', 'their', 'there', 'they', 'them',
    'its', 'it', 'is', 'be', 'to', 'of', 'in', 'on', 'or', 'as', 'at', 'by',
    'if', 'we', 'do', 'does', 'did', 'been', 'being', 'after', 'before',
}
MAX_HISTORY_MESSAGES = 12
MAX_EVIDENCE = 8
_GENERATION_SLOTS = None
_GENERATION_SLOTS_LOCK = threading.Lock()


def _generation_slots():
    global _GENERATION_SLOTS
    with _GENERATION_SLOTS_LOCK:
        if _GENERATION_SLOTS is None:
            _GENERATION_SLOTS = threading.BoundedSemaphore(
                max(1, settings.GENERATION_MAX_CONCURRENCY)
            )
        return _GENERATION_SLOTS


@dataclass
class ParsedGeneration:
    draft: str
    claims: list[dict]
    clarifying_questions: list[str]
    escalation_needed: bool
    escalation_reason: str
    outcome: str


def question_for_case(case):
    """Latest customer-visible message, falling back to the case title."""
    message = (
        CaseMessage.objects.filter(case=case, is_customer_visible=True)
        .order_by('-created_at')
        .first()
    )
    if message and message.content.strip():
        return message.content.strip()
    return case.title.strip()


def history_for_case(case, *, customer_visible_only):
    messages = CaseMessage.objects.filter(case=case)
    if customer_visible_only:
        messages = messages.filter(is_customer_visible=True)
    messages = list(messages.order_by('-created_at')[:MAX_HISTORY_MESSAGES])
    messages.reverse()
    history = []
    for message in messages:
        role = (
            'agent'
            if message.author_id and message.author_id == case.agent_id
            else 'customer'
        )
        history.append(HistoryMessage(role=role, content=message.content))
    return history


def _normalize_claim_citations(raw):
    numbers = []
    if not isinstance(raw, list):
        return numbers
    for value in raw:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number not in numbers:
            numbers.append(number)
    return numbers


def parse_generation_output(text):
    """Parse the provider's typed JSON, degrading to plain draft text."""
    cleaned = (text or '').strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```[a-zA-Z]*\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)
    start = cleaned.find('{')
    end = cleaned.rfind('}')
    if start == -1 or end <= start:
        return ParsedGeneration(
            draft=cleaned,
            claims=[],
            clarifying_questions=[],
            escalation_needed=False,
            escalation_reason='',
            outcome='unparsed',
        )
    try:
        payload = json.loads(cleaned[start : end + 1])
    except (TypeError, ValueError):
        return ParsedGeneration(
            draft=cleaned,
            claims=[],
            clarifying_questions=[],
            escalation_needed=False,
            escalation_reason='',
            outcome='unparsed',
        )
    if not isinstance(payload, dict):
        return ParsedGeneration(
            draft=cleaned,
            claims=[],
            clarifying_questions=[],
            escalation_needed=False,
            escalation_reason='',
            outcome='unparsed',
        )

    draft_text = payload.get('draft')
    if not isinstance(draft_text, str) or not draft_text.strip():
        draft_text = cleaned

    claims = []
    raw_claims = payload.get('claims')
    if isinstance(raw_claims, list):
        for item in raw_claims[:40]:
            if not isinstance(item, dict):
                continue
            claim_text = item.get('text')
            if not isinstance(claim_text, str) or not claim_text.strip():
                continue
            claims.append(
                {
                    'text': claim_text.strip()[:2000],
                    'citations': _normalize_claim_citations(
                        item.get('citations')
                    ),
                }
            )

    questions = []
    raw_questions = payload.get('clarifying_questions')
    if isinstance(raw_questions, list):
        for item in raw_questions[:5]:
            if isinstance(item, str) and item.strip():
                questions.append(item.strip()[:500])

    escalation = payload.get('escalation')
    needed = False
    reason = ''
    if isinstance(escalation, dict):
        needed = bool(escalation.get('needed'))
        raw_reason = escalation.get('reason')
        if isinstance(raw_reason, str):
            reason = raw_reason.strip()[:1000]

    return ParsedGeneration(
        draft=draft_text.strip(),
        claims=claims,
        clarifying_questions=questions,
        escalation_needed=needed,
        escalation_reason=reason,
        outcome='complete',
    )


def _tokens(text):
    return {
        token
        for token in TOKEN_RE.findall((text or '').lower())
        if token not in STOPWORDS
    }


def evaluate_claim_support(claim_text, cited_texts):
    """Deterministic lexical support score (not factual entailment).

    A reviewer must still check the answer. The score only detects claims whose
    wording is unrelated to every cited passage, and missing citations.
    """
    claim_tokens = _tokens(claim_text)
    if not claim_tokens or not cited_texts:
        return 0.0, False
    evidence_tokens = set()
    for text in cited_texts:
        evidence_tokens |= _tokens(text)
    overlap = claim_tokens & evidence_tokens
    score = len(overlap) / len(claim_tokens)
    return round(score, 4), score >= 0.4


def _snapshot_evidence(evidence):
    snapshot = []
    for number, item in enumerate(evidence, start=1):
        snapshot.append(
            {
                'citation_number': number,
                'chunk_id': item.chunk_id,
                'document_id': str(item.document_id),
                'title': item.title,
                'revision': item.revision,
                'page_number': item.page_number,
                'section_title': item.section_title,
                'classification': item.classification,
                'text': item.text,
                'score': item.score,
            }
        )
    return snapshot


def _evidence_inputs(evidence):
    return [
        EvidenceInput(
            number=index,
            title=item.title,
            revision=item.revision,
            text=item.text,
            page_number=item.page_number,
            section_title=item.section_title,
            classification=item.classification,
        )
        for index, item in enumerate(evidence, start=1)
    ]


def _build_draft(
    case,
    *, draft_id, draft_type, user, idempotency_key, evidence, question, release,
    customer_visible_only, retrieval_latency_ms=None,
):
    with transaction.atomic():
        locked_case = SupportCase.objects.select_for_update().get(pk=case.pk)
        last_version = (
            Draft.objects.filter(case=locked_case)
            .order_by('-version')
            .values_list('version', flat=True)
            .first()
            or 0
        )
        draft = Draft.objects.create(
            id=draft_id,
            case=locked_case,
            version=last_version + 1,
            idempotency_key=idempotency_key,
            draft_type=draft_type,
            content='',
            status=Draft.STATUS_GENERATING,
            created_by=user,
            retrieval_latency_ms=retrieval_latency_ms,
            evidence_snapshot=_snapshot_evidence(evidence),
            generation_config={
                'draft_type': draft_type,
                'audience': (
                    'customer' if customer_visible_only else 'team'
                ),
                'question': question[:2000],
                'evidence_count': len(evidence),
                'release_id': str(release.id) if release else None,
                'provider': settings.GENERATION_PROVIDER,
                'max_output_tokens': settings.GENERATION_MAX_OUTPUT_TOKENS,
            },
        )
    return draft


def _finalize(
    draft, generation_output, parsed, evidence, started, reservation=None
):
    by_number = {}
    for number, item in enumerate(evidence, start=1):
        by_number[number] = item

    valid_numbers = []
    for claim in parsed.claims:
        kept = []
        invalid = []
        for number in claim['citations']:
            if number in by_number:
                kept.append(number)
                if number not in valid_numbers:
                    valid_numbers.append(number)
            elif number not in invalid:
                invalid.append(number)
        claim['citations'] = kept
        claim['invalid'] = invalid

    chunks = {}
    if valid_numbers:
        for chunk in DocumentChunk.objects.filter(
            chunk_id__in=[
                by_number[number].chunk_id for number in valid_numbers
            ]
        ).select_related('revision', 'revision__document'):
            chunks[chunk.chunk_id] = chunk

    needs_escalation = parsed.escalation_needed
    escalation_reason = parsed.escalation_reason
    if not evidence:
        needs_escalation = True
        escalation_reason = (
            escalation_reason
            or 'No approved, eligible evidence matched this question.'
        )

    with transaction.atomic():
        fresh = Draft.objects.select_for_update().get(pk=draft.pk)
        fresh.content = parsed.draft
        fresh.status = Draft.STATUS_COMPLETE
        fresh.clarifying_questions = parsed.clarifying_questions
        fresh.escalation_needed = needs_escalation
        fresh.escalation_reason = escalation_reason
        fresh.provider_outcome = parsed.outcome
        fresh.generation_model = generation_output.model
        fresh.generation_tokens_input = generation_output.input_tokens
        fresh.generation_tokens_output = generation_output.output_tokens
        fresh.generation_latency_ms = int(
            (time.monotonic() - started) * 1000
        )
        fresh.save(
            update_fields=[
                'content', 'status', 'clarifying_questions',
                'escalation_needed', 'escalation_reason',
                'provider_outcome', 'generation_model',
                'generation_tokens_input', 'generation_tokens_output',
                'generation_latency_ms', 'updated_at',
            ]
        )

        fresh.citations.all().delete()
        citation_rows = []
        for number in valid_numbers:
            evidence_item = by_number[number]
            chunk = chunks.get(evidence_item.chunk_id)
            if chunk is None:
                continue
            citation_rows.append(
                DraftCitation(
                    draft=fresh,
                    document_id=chunk.revision.document_id,
                    revision_id=chunk.revision_id,
                    chunk=chunk,
                    citation_number=number,
                    relevance_score=evidence_item.score,
                )
            )
        if citation_rows:
            DraftCitation.objects.bulk_create(citation_rows)

        claim_rows = []
        offset = 0
        for claim in parsed.claims:
            cited_texts = [
                by_number[number].text
                for number in claim['citations']
                if number in by_number
            ]
            score, supported = evaluate_claim_support(
                claim['text'], cited_texts
            )
            if not claim['citations']:
                supported = False
            claim_rows.append(
                DraftClaim(
                    draft=fresh,
                    claim_text=claim['text'],
                    citation_numbers=claim['citations'],
                    supported=supported,
                    support_score=score,
                    invalid_citation_numbers=claim.get('invalid', []),
                    start_offset=offset,
                    end_offset=offset + len(claim['text']),
                )
            )
            offset += len(claim['text']) + 1
        if claim_rows:
            DraftClaim.objects.bulk_create(claim_rows)
        if reservation is not None:
            billing_services.settle_quota(
                reservation.pk, reservation.amount_reserved
            )
    return fresh


def generate_draft(
    case,
    *,
    draft_type,
    user,
    idempotency_key=None,
    question=None,
    release=None,
):
    """Generate one customer reply or internal note and persist the result."""
    if idempotency_key:
        existing = Draft.objects.filter(
            idempotency_key=idempotency_key, case=case
        ).first()
        if existing is not None:
            return existing

    if release is None and case.customer_environment_id:
        release = case.customer_environment.release

    customer_visible_only = draft_type == CUSTOMER_REPLY
    question = (question or question_for_case(case)).strip()
    history = history_for_case(
        case, customer_visible_only=customer_visible_only
    )

    retrieval_started = time.monotonic()
    result = search_knowledge(
        case.organization,
        question,
        release=release,
        customer_account=case.customer_account,
        customer_visible_only=customer_visible_only,
        limit=MAX_EVIDENCE,
    )
    retrieval_ms = int((time.monotonic() - retrieval_started) * 1000)
    evidence = result.evidence

    if idempotency_key:
        existing = Draft.objects.filter(
            idempotency_key=idempotency_key, case=case
        ).first()
        if existing is not None:
            return existing

    draft_id = uuid.uuid4()
    reservation = billing_services.reserve_quota(
        case.organization,
        QuotaReservation.RESOURCE_GENERATION,
        1,
        reference_type='draft',
        reference_id=draft_id,
    )
    try:
        draft = _build_draft(
            case,
            draft_id=draft_id,
            draft_type=draft_type,
            user=user,
            idempotency_key=idempotency_key,
            evidence=evidence,
            question=question,
            release=release,
            customer_visible_only=customer_visible_only,
            retrieval_latency_ms=retrieval_ms,
        )
    except Exception:
        billing_services.release_quota(reservation.pk)
        raise

    generation_input = GenerationInput(
        draft_type=draft_type,
        question=question,
        customer_name=case.customer_account.name,
        history=history,
        evidence=_evidence_inputs(evidence),
    )
    started = time.monotonic()
    slots = _generation_slots()
    acquired = slots.acquire(timeout=5)
    try:
        if not acquired:
            raise GenerationError(
                'generation_busy',
                'Too many drafts are being generated; retry shortly.',
            )
        output = get_generator().generate(generation_input)
    except GenerationError as error:
        partial = (error.partial_text or '').strip()
        with transaction.atomic():
            fresh = Draft.objects.select_for_update().get(pk=draft.pk)
            fresh.content = partial
            fresh.status = (
                Draft.STATUS_PARTIAL if partial else Draft.STATUS_FAILED
            )
            fresh.provider_outcome = (
                'partial' if partial else 'failed'
            )
            fresh.error_code = error.code
            fresh.escalation_needed = True
            fresh.escalation_reason = (
                'Generation was interrupted; retry or continue from the '
                'partial text.'
                if partial
                else 'Generation failed; retry when the provider is available.'
            )
            fresh.generation_latency_ms = int(
                (time.monotonic() - started) * 1000
            )
            fresh.save(
                update_fields=[
                    'content', 'status', 'provider_outcome', 'error_code',
                    'escalation_needed', 'escalation_reason',
                    'generation_latency_ms', 'updated_at',
                ]
            )
        billing_services.release_quota(reservation.pk)
        return fresh
    except Exception:
        billing_services.release_quota(reservation.pk)
        raise
    finally:
        if acquired:
            slots.release()

    parsed = parse_generation_output(output.text)
    try:
        return _finalize(
            draft, output, parsed, evidence, started, reservation=reservation
        )
    except Exception:
        billing_services.release_quota(reservation.pk)
        raise


def discover_interrupted_drafts(*, older_than_minutes=10):
    """Settle drafts left ``generating`` by a crashed process.

    Output cannot be recovered after a crash, so a generating draft is marked
    failed (or partial when it already has text) and made reviewable. It is
    never silently retried, because that could double provider spend.
    """
    cutoff = timezone.now() - timedelta(minutes=max(1, older_than_minutes))
    drafts = Draft.objects.filter(
        status=Draft.STATUS_GENERATING, updated_at__lt=cutoff
    )
    updated = 0
    for draft in drafts:
        draft.status = (
            Draft.STATUS_PARTIAL
            if draft.content.strip()
            else Draft.STATUS_FAILED
        )
        draft.provider_outcome = 'interrupted'
        draft.error_code = 'generation_interrupted'
        draft.escalation_needed = True
        draft.escalation_reason = (
            'Generation was interrupted before a terminal result was stored.'
        )
        draft.save(
            update_fields=[
                'status', 'provider_outcome', 'error_code',
                'escalation_needed', 'escalation_reason', 'updated_at',
            ]
        )
        billing_services.release_reference(
            draft.case.organization_id,
            QuotaReservation.RESOURCE_GENERATION,
            'draft',
            draft.id,
        )
        updated += 1
    return updated


def citation_warnings(draft):
    """Report citations that no longer point at eligible, current knowledge."""
    case = draft.case
    customer_visible_only = draft.draft_type == CUSTOMER_REPLY
    release = None
    if case.customer_environment_id:
        release = case.customer_environment.release
    eligible = set(
        eligible_documents(
            case.organization,
            release=release,
            customer_account=case.customer_account,
            customer_visible_only=customer_visible_only,
        ).values_list('id', flat=True)
    )
    warnings = []
    for citation in draft.citations.select_related(
        'document', 'revision'
    ).order_by('citation_number'):
        document = citation.document
        reason = None
        if (
            document.approval_status != KnowledgeDocument.APPROVAL_APPROVED
            or document.active_revision is None
        ):
            reason = 'withdrawn'
        elif document.active_revision != citation.revision.revision:
            reason = 'outdated_revision'
        elif document.expires_at and document.expires_at <= timezone.now():
            reason = 'expired'
        elif citation.revision.status != 'ready':
            reason = 'revision_not_ready'
        elif document.id not in eligible:
            reason = 'no_longer_eligible'
        if reason:
            warnings.append(
                {
                    'citation_number': citation.citation_number,
                    'document_id': str(document.id),
                    'title': document.title,
                    'reason': reason,
                }
            )
    return warnings
