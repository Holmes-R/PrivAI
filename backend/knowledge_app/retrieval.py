"""Shared hybrid retrieval for search and answer drafting.

One service produces the evidence set for every consumer. It combines:

* exact-identifier matching (error codes, versions, ticket IDs),
* PostgreSQL full-text search (SQLite falls back to token matching for tests),
* vector similarity over pgvector (in-process cosine on SQLite),

and fuses the ranked lists with reciprocal rank fusion. Eligibility always comes
from :mod:`knowledge_app.eligibility`, so retrieval cannot disagree with the
document API about approvals, expiry, release ranges or customer restrictions.

Diagnostics are opt-in and must be gated by the caller to staff roles.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.db import connection
from django.db.models import F, FloatField, Q
from django.db.models.expressions import RawSQL

from .eligibility import eligible_documents
from .ingestion.embeddings import EmbeddingError, embed_texts
from .models import DocumentChunk, DocumentRevision, KnowledgeDocument

TOKEN_RE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.:/-]*')
IDENTIFIER_RE = re.compile(
    r'^(?:[A-Za-z]+[-_]?\d+|\d+(?:\.\d+)+|ERR[-_]?\d+|[A-Z]{2,}[-_]?\d+)$'
)
RRF_K = 60


@dataclass
class Evidence:
    chunk_id: str
    document_id: str
    title: str
    revision: int
    text: str
    score: float
    page_number: int | None = None
    section_title: str | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    classification: str = KnowledgeDocument.CLASSIFICATION_INTERNAL
    strategies: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self):
        return {
            'chunk_id': self.chunk_id,
            'document_id': str(self.document_id),
            'title': self.title,
            'revision': self.revision,
            'text': self.text,
            'score': round(self.score, 6),
            'page_number': self.page_number,
            'section_title': self.section_title,
            'start_offset': self.start_offset,
            'end_offset': self.end_offset,
            'classification': self.classification,
            'strategies': list(self.strategies),
        }


@dataclass
class SearchResult:
    query: str
    evidence: list[Evidence]
    diagnostics: dict | None = None


def _chunk_queryset(
    organization,
    *,
    release=None,
    customer_account=None,
    customer_visible_only=False,
):
    documents = eligible_documents(
        organization,
        release=release,
        customer_account=customer_account,
        customer_visible_only=customer_visible_only,
    )
    return (
        DocumentChunk.objects.filter(
            revision__document__in=documents,
            revision__revision=F('revision__document__active_revision'),
            revision__status=DocumentRevision.STATUS_READY,
        )
        .select_related('revision', 'revision__document')
    )


def _terms(query):
    seen = []
    lowered = query.lower()
    for match in TOKEN_RE.finditer(lowered):
        term = match.group().strip('._:/-')
        if len(term) >= 2 and term not in seen:
            seen.append(term)
    return seen


def _identifier_terms(query):
    terms = []
    for raw in TOKEN_RE.findall(query):
        candidate = raw.strip('.,;:()[]{}"\'')
        if IDENTIFIER_RE.match(candidate) and candidate.lower() not in terms:
            terms.append(candidate.lower())
    return terms


def _lexical_candidates(base, query, limit):
    terms = _terms(query)
    if not terms:
        return []
    if connection.vendor == 'postgresql':
        # Match the GIN index created in migration 0001 exactly:
        # ``to_tsvector('english', text)``. Using RawSQL keeps the eligibility
        # ORM filters (and therefore tenant/release/customer rules) intact.
        match = (
            "to_tsvector('english', text) @@ "
            "websearch_to_tsquery('english', %s)"
        )
        rank = (
            "ts_rank(to_tsvector('english', text), "
            "websearch_to_tsquery('english', %s))"
        )
        rows = (
            base.extra(where=[match], params=[query])
            .extra(
                select={'rank': rank},
                select_params=[query],
                order_by=['-rank', 'pk'],
            )
            .values_list('pk', flat=True)[:limit]
        )
        return list(rows)

    # SQLite/test fallback: require every term, then rank by frequency.
    condition = Q()
    for term in terms[:8]:
        condition &= Q(text__icontains=term)
    rows = list(
        base.filter(condition).order_by('pk')[: max(limit * 4, limit)]
    )
    scored = []
    for chunk in rows:
        text = (chunk.text or '').lower()
        score = sum(text.count(term) for term in terms)
        scored.append((score, str(chunk.pk)))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [row[1] for row in scored[:limit]]


def _identifier_candidates(base, query, limit):
    terms = _identifier_terms(query)
    if not terms:
        return []
    condition = Q()
    for term in terms[:8]:
        condition |= Q(text__icontains=term)
    rows = list(base.filter(condition).order_by('pk')[: max(limit * 4, limit)])
    scored = []
    for chunk in rows:
        text = (chunk.text or '').lower()
        hits = sum(text.count(term) for term in terms)
        if hits:
            scored.append((hits, str(chunk.pk)))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [row[1] for row in scored[:limit]]


def _vector_literal(vector):
    return '[' + ','.join(f'{value:.7f}' for value in vector) + ']'


def _vector_candidates(base, query, limit):
    if not settings.RETRIEVAL_VECTOR_ENABLED:
        return [], 'disabled'
    try:
        embedding = embed_texts([query])
    except EmbeddingError as error:
        return [], error.code
    except Exception:
        return [], 'embedding_unavailable'
    if not embedding.vectors:
        return [], 'empty_embedding'
    vector = embedding.vectors[0]
    if connection.vendor == 'postgresql':
        literal = _vector_literal(vector)
        rows = (
            base.filter(embedding__isnull=False)
            .annotate(
                distance=RawSQL(
                    'embedding <=> %s::vector', [literal], output_field=FloatField()
                )
            )
            .order_by('distance')
            .values_list('pk', flat=True)[:limit]
        )
        return list(rows), None

    # SQLite/test fallback: bounded in-process cosine similarity.
    rows = base.filter(embedding__isnull=False).values_list(
        'pk', 'embedding'
    )[: settings.RETRIEVAL_VECTOR_CANDIDATES]
    scored = []
    for chunk_id, stored in rows:
        if not stored:
            continue
        score = _cosine(vector, stored)
        if score > 0:
            scored.append((score, str(chunk_id)))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [row[1] for row in scored[:limit]], None


def _cosine(left, right):
    if len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


def _rrf(ranked_lists, limit):
    scores = {}
    strategies = {}
    for name, ids in ranked_lists.items():
        for rank, chunk_id in enumerate(ids, start=1):
            chunk_id = str(chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
            strategies.setdefault(chunk_id, []).append(name)
    ordered = sorted(
        scores.items(), key=lambda item: (-item[1], item[0])
    )[:limit]
    return ordered, strategies


def _dedupe(rows):
    """Drop overlapping passages from the same revision and duplicate text."""
    selected = []
    seen_text = set()
    for chunk in rows:
        normalized = re.sub(r'\s+', ' ', chunk.text or '').strip().lower()
        if not normalized or normalized in seen_text:
            continue
        start = chunk.start_offset or 0
        end = chunk.end_offset or 0
        overlapping = False
        for previous in selected:
            if previous.revision_id != chunk.revision_id:
                continue
            previous_start = previous.start_offset or 0
            previous_end = previous.end_offset or 0
            overlap = min(end, previous_end) - max(start, previous_start)
            if overlap <= 0:
                continue
            smaller = min(end - start, previous_end - previous_start)
            if smaller and overlap / smaller >= 0.6:
                overlapping = True
                break
        if overlapping:
            continue
        seen_text.add(normalized)
        selected.append(chunk)
    return selected


def search_knowledge(
    organization,
    query,
    *,
    release=None,
    customer_account=None,
    customer_visible_only=False,
    limit=None,
    include_diagnostics=False,
):
    """Return fused evidence for ``query`` inside one tenant."""
    started = time.monotonic()
    query = (query or '').strip()
    limit = max(1, int(limit or settings.RETRIEVAL_FINAL_LIMIT))
    if not query:
        return SearchResult(query=query, evidence=[])

    base = _chunk_queryset(
        organization,
        release=release,
        customer_account=customer_account,
        customer_visible_only=customer_visible_only,
    )
    per_strategy = max(limit, settings.RETRIEVAL_CANDIDATES)

    ranked = {}
    diagnostics = {}
    identifiers = _identifier_candidates(base, query, per_strategy)
    ranked['identifier'] = identifiers
    diagnostics['identifier'] = len(identifiers)

    lexical = _lexical_candidates(base, query, per_strategy)
    ranked['full_text'] = lexical
    diagnostics['full_text'] = len(lexical)

    vectors, vector_error = _vector_candidates(base, query, per_strategy)
    ranked['vector'] = vectors
    diagnostics['vector'] = len(vectors)
    if vector_error:
        diagnostics['vector_error'] = vector_error

    fused, strategies = _rrf(ranked, limit * 3)
    if not fused:
        if include_diagnostics:
            diagnostics['elapsed_ms'] = round(
                (time.monotonic() - started) * 1000, 2
            )
            return SearchResult(query=query, evidence=[], diagnostics=diagnostics)
        return SearchResult(query=query, evidence=[])

    chunk_ids = [chunk_id for chunk_id, _ in fused]
    chunks = {
        str(chunk.pk): chunk
        for chunk in DocumentChunk.objects.filter(pk__in=chunk_ids)
        .select_related('revision', 'revision__document')
    }
    ordered_chunks = [
        chunks[chunk_id] for chunk_id in chunk_ids if chunk_id in chunks
    ]
    score_by_id = dict(fused)
    rows = _dedupe(ordered_chunks)[:limit]

    evidence = []
    for chunk in rows:
        document = chunk.revision.document
        evidence.append(
            Evidence(
                chunk_id=chunk.chunk_id,
                document_id=document.id,
                title=document.title,
                revision=chunk.revision.revision,
                text=chunk.text,
                score=score_by_id.get(str(chunk.pk), 0.0),
                page_number=chunk.page_number,
                section_title=chunk.section_title,
                start_offset=chunk.start_offset,
                end_offset=chunk.end_offset,
                classification=document.classification,
                strategies=tuple(strategies.get(str(chunk.pk), [])),
            )
        )

    if include_diagnostics:
        diagnostics['candidates'] = sum(
            len(values) for values in ranked.values()
        )
        diagnostics['fused'] = len(fused)
        diagnostics['returned'] = len(evidence)
        diagnostics['elapsed_ms'] = round(
            (time.monotonic() - started) * 1000, 2
        )
        return SearchResult(query=query, evidence=evidence, diagnostics=diagnostics)
    return SearchResult(query=query, evidence=evidence)
