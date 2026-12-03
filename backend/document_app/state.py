"""Small state machine shared by the API and the preview endpoint."""


def document_state(doc):
    """One of ``empty``, ``processing``, ``failed`` or ``ready``.

    ``active_revision`` is the revision that search may use. A failed
    replacement therefore reports ``failed`` while still serving the previous
    active revision.
    """
    if doc.active_revision is None:
        return "failed" if doc.ingestion_status == "failed" else "processing"
    if doc.ingestion_status == "failed":
        return "failed"
    if doc.ingestion_status == "processing":
        return "processing"
    indexed = bool(doc.chunk_count) or (
        doc.active_revision == 0 and doc.chunk_count is None
    )
    return "ready" if indexed else "empty"
