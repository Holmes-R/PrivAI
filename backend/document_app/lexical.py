"""Passage-level lexical candidates and reciprocal rank fusion."""
import re
from collections import defaultdict

from django.db.models import F
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector

from .models import SearchPassage

ATOM = re.compile(r"[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*")


def identifiers(text):
    return sorted({word.lower() for word in ATOM.findall(text)
                   if any(c.isdigit() for c in word) and any(c.isalpha() for c in word)})


def save_batch(document_id, revision, batch):
    rows = [
        SearchPassage(document_id=document_id, revision=revision, chunk_id=key,
                      body=text, identifiers=identifiers(text), metadata=meta)
        for key, text, meta in zip(batch["ids"], batch["documents"], batch["metadatas"], strict=True)
    ]
    SearchPassage.objects.bulk_create(rows, update_conflicts=True,
        unique_fields=["document", "revision", "chunk_id"], update_fields=["body", "identifiers", "metadata"])


def candidates(query, active, limit):
    from .retrieval import build_hits

    rows = SearchPassage.objects.filter(document_id__in=active, revision=F("document__active_revision"))
    codes = identifiers(query)
    if codes:
        rows = rows.filter(identifiers__contains=codes).order_by("document_id", "chunk_id")
    else:
        search = SearchQuery(query, config="english", search_type="websearch")
        vector = SearchVector("body", config="english")
        rows = rows.annotate(relevance=SearchRank(vector, search)).filter(
            relevance__gt=0
        ).order_by("-relevance", "document_id", "chunk_id")
    rows = list(rows[:limit])
    result = {"ids": [row.chunk_id for row in rows], "documents": [row.body for row in rows],
              "metadatas": [row.metadata for row in rows], "distances": [0.0] * len(rows)}
    hits = build_hits(result, active, "lexical")
    for rank, hit in enumerate(hits, 1):
        hit["score"] = 1 / rank
    return hits


def fuse(lists, limit):
    from .retrieval import dedupe_hits

    scores = defaultdict(float)
    by_key = {}
    for hits in lists:
        for rank, hit in enumerate(hits, 1):
            key = (hit["document_id"], hit["revision"], hit["chunk_id"])
            scores[key] += 1 / (60 + rank)
            by_key[key] = hit
    ranked = sorted(by_key, key=lambda key: (-scores[key], key))
    combined = [dict(by_key[key], metric="rrf", score=scores[key]) for key in ranked]
    return dedupe_hits(combined)[:limit]
