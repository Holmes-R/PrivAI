"""Structured citations and validation of model-generated source IDs."""

from __future__ import annotations

import re

from django.urls import reverse

CITATION_RE = re.compile(r"\[Source\s+(\d+)(?:\s*[:\-–—][^\]]*)?\]", re.IGNORECASE)


def compact_citation(hit, source_id=None):
    """Return the compact reference that is safe to persist with a chat row."""
    data = {
        "document_id": hit.get("document_id"),
        "revision": hit.get("revision", 0),
        "chunk_id": hit.get("chunk_id"),
        "title": hit.get("title", ""),
        "page": hit.get("page"),
        "section": hit.get("section", ""),
        "excerpt": (hit.get("excerpt") or hit.get("text") or "")[:400],
        "score": hit.get("score"),
        "metric": hit.get("metric", "cosine"),
    }
    if source_id is not None:
        data["source_id"] = source_id
    if hit.get("open_url"):
        data["open_url"] = hit["open_url"]
    return data


def cited_source_ids(answer):
    return [int(match.group(1)) for match in CITATION_RE.finditer(answer or "")]


def validate_citations(answer, citations):
    """Check every generated ``[Source N]`` against retrieved evidence."""
    cited = cited_source_ids(answer)
    valid = sorted({index for index in cited if 1 <= index <= len(citations)})
    invalid = sorted({index for index in cited if not 1 <= index <= len(citations)})
    return {
        "cited": valid,
        "invalid": invalid,
        "supported": bool(valid) and not invalid,
    }


def normalize_history_source(source, documents):
    """Render new compact references and legacy full-text sources uniformly."""
    if not isinstance(source, dict):
        return None
    document_id = source.get("document_id")
    revision = source.get("revision", 0)
    info = documents.get(document_id)
    if document_id is None:
        status = "unknown"
    elif info is None:
        status = "removed"
    elif info.get("revision") != revision:
        status = "superseded"
    else:
        status = "available"

    if status == "removed":
        return {"document_id": document_id, "revision": revision, "status": status}

    chunk_id = source.get("chunk_id")
    excerpt = source.get("excerpt") or source.get("text") or ""
    item = {
        "document_id": document_id,
        "revision": revision,
        "chunk_id": chunk_id,
        "title": source.get("title") or (info or {}).get("title", ""),
        "page": source.get("page"),
        "section": source.get("section", ""),
        # Legacy rows stored a full passage; keep it readable. New rows store
        # only a short excerpt.
        "excerpt": excerpt[: 400 if chunk_id else 2000],
        "status": status,
        "legacy": not bool(chunk_id),
    }
    if status == "available" and chunk_id:
        item["open_url"] = reverse("document-source", args=[document_id, chunk_id])
    return item
