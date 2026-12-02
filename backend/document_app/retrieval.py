from django.urls import reverse

from .lifecycle import revision_key
from .models import Document
from .vector_store import get_embedding_model, get_user_collection


def active_documents(user_id, document_id=None):
    docs = Document.objects.filter(user_id=user_id, active_revision__isnull=False)
    if document_id is not None:
        docs = docs.filter(pk=document_id)
    return {
        pk: (revision, title)
        for pk, revision, title in docs.values_list("pk", "active_revision", "title")
    }


def retrieve(user_id, query, limit, active):
    if not active:
        return []
    legacy = [pk for pk, (rev, _) in active.items() if rev == 0]
    keys = [revision_key(pk, rev) for pk, (rev, _) in active.items() if rev]
    filters = []
    if legacy:
        filters.append({"document_id": {"$in": legacy}})
    if keys:
        filters.append({"revision_key": {"$in": keys}})
    result = get_user_collection(user_id).query(
        query_embeddings=get_embedding_model().encode([query]).tolist(),
        n_results=limit,
        where=filters[0] if len(filters) == 1 else {"$or": filters},
        include=["documents", "metadatas", "distances"],
    )
    hits = []
    for text, meta, distance in zip(
        result["documents"][0], result["metadatas"][0], result["distances"][0]
    ):
        pk = meta.get("doc_id", meta.get("document_id"))
        rev = meta.get("revision", 0)
        if pk not in active or active[pk][0] != rev:
            continue
        hits.append(
            {
                "document_id": pk,
                "revision": rev,
                "title": active[pk][1],
                "source_url": reverse("document-preview", args=[pk])
                + f"?revision={rev}",
                "text": text,
                "score": round(1 - distance, 4),
            }
        )
    return hits


def still_active(hits, user_id):
    rows = Document.objects.filter(
        user_id=user_id, pk__in=[h["document_id"] for h in hits]
    )
    current = dict(rows.values_list("pk", "active_revision"))
    return [h for h in hits if current.get(h["document_id"]) == h["revision"]]
