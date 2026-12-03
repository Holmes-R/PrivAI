"""One retrieval path shared by search, Q&A and the evaluation harness."""

from __future__ import annotations

import re
from itertools import pairwise

from django.conf import settings
from django.urls import reverse

from .access import accessible_documents
from .lifecycle import revision_key
from .vector_store import get_embedding_model, get_user_collection

EXCERPT_CHARS = 400
_WORD = re.compile(r"[a-z0-9]+")


def score_from_distance(distance, metric="cosine"):
    """Convert a store distance into an explicit, bounded similarity score."""
    try:
        value = max(0.0, float(distance))
    except (TypeError, ValueError):
        return 0.0
    if metric == "l2":
        # Chroma's squared L2 distance; map to (0, 1].
        score = 1.0 / (1.0 + value)
    else:
        score = 1.0 - value
    return round(max(0.0, min(1.0, score)), 4)


def collection_metric(store, default):
    """Report the metric a collection was actually created with.

    Collections created before the cosine rollout keep their original space, so
    a global setting alone would mislabel their distances.
    """
    metadata = getattr(store, "metadata", None)
    space = metadata.get("hnsw:space") if isinstance(metadata, dict) else None
    return space if space in {"cosine", "l2"} else default


def _first(result, key):
    value = result.get(key)
    if not value:
        return []
    if isinstance(value[0], list):
        return value[0]
    return value


def _legacy_id(document_id, revision, index):
    return f"doc{document_id}_c{index}"


def build_hits(result, active, metric):
    """Normalize raw store rows into evidence with structured citations."""
    ids = _first(result, "ids")
    documents = _first(result, "documents")
    metadatas = _first(result, "metadatas")
    distances = _first(result, "distances")
    hits = []
    for index, (text, meta, distance) in enumerate(
        zip(documents, metadatas, distances)
    ):
        meta = meta or {}
        document_id = meta.get("doc_id", meta.get("document_id"))
        try:
            revision = int(meta.get("revision", 0))
        except (TypeError, ValueError):
            revision = 0
        if document_id not in active or active[document_id][0] != revision:
            continue
        chunk_id = ids[index] if index < len(ids) and ids[index] else None
        chunk_id = chunk_id or meta.get("chunk_id")
        if not chunk_id:
            chunk_id = _legacy_id(document_id, revision, index)
        page = meta.get("page")
        if not isinstance(page, int):
            page = None
        text = text or ""
        hits.append(
            {
                "document_id": document_id,
                "revision": revision,
                "title": active[document_id][1],
                "chunk_id": chunk_id,
                "page": page,
                "section": meta.get("section") or "",
                "content_type": meta.get("content_type", "text"),
                "text": text,
                "excerpt": text[:EXCERPT_CHARS],
                "score": score_from_distance(distance, metric),
                "metric": metric,
                "source_url": reverse("document-preview", args=[document_id])
                + f"?revision={revision}",
                "open_url": reverse("document-source", args=[document_id, chunk_id]),
            }
        )
    return hits


def _shingles(text):
    words = _WORD.findall(text.lower())
    if len(words) < 2:
        return set(words)
    return set(pairwise(words))


def _near_duplicate(left, right, threshold=0.9):
    left_shingles, right_shingles = _shingles(left), _shingles(right)
    if not left_shingles or not right_shingles:
        return left.strip().lower() == right.strip().lower()
    overlap = len(left_shingles & right_shingles)
    return overlap / len(left_shingles | right_shingles) >= threshold


def dedupe_hits(hits, threshold=0.9):
    """Drop overlapping evidence, keeping the highest-scoring copy."""
    kept = []
    for hit in sorted(hits, key=lambda row: row["score"], reverse=True):
        text = hit.get("text") or ""
        if any(_near_duplicate(text, other.get("text") or "", threshold) for other in kept):
            continue
        kept.append(hit)
    return kept


def select_hits(hits, limit, *, min_score=None, margin=None, dedupe=True):
    """Apply an absolute floor plus a relative margin, then cap the result."""
    if min_score is None:
        min_score = settings.RETRIEVAL_MIN_SCORE
    if margin is None:
        margin = settings.RETRIEVAL_SCORE_MARGIN
    if dedupe:
        hits = dedupe_hits(hits)
    if not hits:
        return []
    cutoff = max(min_score, hits[0]["score"] - margin)
    return [hit for hit in hits if hit["score"] >= cutoff][:limit]


def _query_store(store, query, fetch, active, metric, embedder):
    legacy = [pk for pk, row in active.items() if row[0] == 0]
    keys = [revision_key(pk, row[0]) for pk, row in active.items() if row[0]]
    filters = []
    if legacy:
        filters.append({"document_id": {"$in": legacy}})
    if keys:
        filters.append({"revision_key": {"$in": keys}})
    if not filters:
        return []
    where = filters[0] if len(filters) == 1 else {"$or": filters}
    result = store.query(
        query_embeddings=embedder.encode([query]).tolist(),
        n_results=fetch,
        where=where,
        include=["documents", "metadatas", "distances"],
    )
    return build_hits(result, active, metric)


def retrieve(
    user_id,
    query,
    limit,
    active,
    *,
    embedder=None,
    store=None,
    metric=None,
    min_score=None,
    margin=None,
    dedupe=True,
    mode=None,
):
    if not active:
        return []
    from .lexical import candidates, fuse, identifiers
    mode = mode or ("vector" if store is not None else settings.SEARCH_MODE)
    # Fetch extra candidates so dedupe and the cutoff do not starve the result.
    fetch = max(limit, min(50, limit * max(1, settings.RETRIEVAL_FETCH_MULTIPLIER)))
    lexical = candidates(query, active, fetch) if mode != "vector" else []
    if mode == "lexical":
        return dedupe_hits(lexical)[:limit]
    embedder = embedder or get_embedding_model()
    hits = []

    if store is not None:
        store_metric = metric or collection_metric(store, settings.RETRIEVAL_METRIC)
        hits.extend(
            _query_store(store, query, fetch, active, store_metric, embedder)
        )
    else:
        # Documents keep their creator's collection. Group authorized documents
        # by creator so a shared workspace can search several collections
        # without ever querying a workspace the user cannot see.
        groups = {}
        for document_id, row in active.items():
            owner_id = row[2] if len(row) > 2 and row[2] is not None else user_id
            groups.setdefault(owner_id, {})[document_id] = row
        for owner_id, group_active in groups.items():
            owner_store = get_user_collection(owner_id)
            store_metric = metric or collection_metric(
                owner_store, settings.RETRIEVAL_METRIC
            )
            hits.extend(
                _query_store(
                    owner_store, query, fetch, group_active, store_metric, embedder
                )
            )

    vectors = select_hits(hits, fetch, min_score=min_score, margin=margin, dedupe=dedupe)
    if mode == "vector":
        return vectors[:limit]
    codes = set(identifiers(query))
    if codes:
        vectors = [hit for hit in vectors if codes.issubset(identifiers(hit["text"]))]
    return fuse([lexical, vectors], limit)


def still_active(hits, user):
    ids = [hit["document_id"] for hit in hits if hit.get("document_id")]
    rows = accessible_documents(user).filter(pk__in=ids)
    current = dict(rows.values_list("pk", "active_revision"))
    return [
        hit
        for hit in hits
        if current.get(hit["document_id"]) == hit["revision"]
    ]
