"""Revision-keyed extracted text shared by preview and generation.

The revision is part of the key, so replacing a document never serves stale
text. The caller must authorize the document before calling these helpers.
"""

from __future__ import annotations

from .models import Document, DocumentText
from .utils import extract_text_from_file


def effective_revision(doc: Document) -> int:
    """The revision that is currently readable for this document."""
    return doc.active_revision if doc.active_revision is not None else doc.revision


def stored_text(doc: Document, revision: int | None = None):
    revision = effective_revision(doc) if revision is None else revision
    row = (
        DocumentText.objects.filter(document_id=doc.pk, revision=revision)
        .only("text", "word_count")
        .first()
    )
    return (row.text, row.word_count) if row is not None else (None, None)


def ensure_document_text(doc: Document, revision: int | None = None):
    """Return text for a revision, extracting and storing it once if needed."""
    revision = effective_revision(doc) if revision is None else revision
    text, word_count = stored_text(doc, revision)
    if text is not None:
        return text, word_count
    if not doc.file:
        text = ""
    else:
        text = extract_text_from_file(doc.file, doc.file_type)
    word_count = len(text.split())
    DocumentText.objects.update_or_create(
        document_id=doc.pk,
        revision=revision,
        defaults={"text": text, "word_count": word_count},
    )
    return text, word_count


def prefetch_document_texts(docs):
    """Return ``{document_id: text}`` for revisions that are already stored.

    Documents without a stored revision are omitted so callers can distinguish
    "not extracted yet" from a legitimately empty document.
    """
    docs = list(docs)
    if not docs:
        return {}
    revisions = {doc.pk: effective_revision(doc) for doc in docs}
    rows = DocumentText.objects.filter(
        document_id__in=revisions.keys()
    ).only("document_id", "revision", "text")
    stored = {(row.document_id, row.revision): row.text for row in rows}
    return {
        doc.pk: stored[(doc.pk, revisions[doc.pk])]
        for doc in docs
        if (doc.pk, revisions[doc.pk]) in stored
    }


def ensure_document_texts(docs):
    """Return ``{document_id: text}``, extracting any missing revisions once."""
    docs = list(docs)
    texts = prefetch_document_texts(docs)
    for doc in docs:
        if doc.pk not in texts:
            texts[doc.pk] = ensure_document_text(doc)[0]
    return texts
