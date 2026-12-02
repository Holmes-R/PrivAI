import hashlib
import os
from pathlib import Path
from uuid import uuid4

from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import F

from .models import Document, RevisionWork
from .uploads import read_upload, upload_text
from .utils import chunk_text
from .vector_store import get_embedding_model, get_user_collection


def revision_key(document_id, revision):
    return f"{document_id}:{revision}"


def vector_filter(work):
    if work.revision == 0:
        return {"document_id": work.document_id}
    return {"revision_key": revision_key(work.document_id, work.revision)}


def lock_document(pk):
    # The write also serializes writers on SQLite, where SELECT FOR UPDATE is a no-op.
    return Document.objects.filter(pk=pk).update(revision=F("revision"))


@transaction.atomic
def submit(user, values, pk=None):
    values = values.copy()
    file = values.pop("file", None)
    if pk is None:
        doc = Document(user=user)
    else:
        lock_document(pk)
        doc = Document.objects.get(pk=pk, user=user)
    doc.title = values.get("title", doc.title)
    for field in ("remote_id", "remote_url"):
        if field in values:
            setattr(doc, field, values[field])
    if file is None:
        if pk is None:
            doc.revision = 0
            doc.ingestion_status = "legacy"
            doc.file_type = values["file_type"]
            doc.save()
            RevisionWork.objects.create(
                document_id=doc.pk,
                owner_id=user.pk,
                revision=0,
                file_type=doc.file_type,
            )
        else:
            doc.save(update_fields=["title", "remote_id", "remote_url", "updated_at"])
        return doc
    kind = values.get("file_type")
    current = (
        RevisionWork.objects.defer("payload").get(document_id=pk, revision=doc.revision)
        if pk
        else None
    )
    if not kind and current:
        kind = current.file_type
    data = read_upload(file, kind)
    digest = hashlib.sha256(data).hexdigest()
    if (
        current
        and current.revision
        and current.file_type == kind
        and doc.content_hash == digest
    ):
        doc.save(update_fields=["title", "remote_id", "remote_url", "updated_at"])
        if doc.ingestion_status != "ready":
            transaction.on_commit(lambda: process(current.pk))
        return doc
    if pk:
        doc.revision += 1
    else:
        doc.file_type = kind
    doc.content_hash = digest
    doc.ingestion_status = "processing"
    doc.failure_reason = ""
    doc.save()
    # Keep the previous active revision readable until the new one is published.
    jobs = RevisionWork.objects.filter(document_id=doc.pk, cleanup=False)
    if doc.active_revision is not None:
        jobs = jobs.exclude(revision=doc.active_revision)
    jobs.update(cleanup=True, payload=None)
    name = Path(file.name).name[-52:]
    job = RevisionWork.objects.create(
        document_id=doc.pk,
        owner_id=user.pk,
        revision=doc.revision,
        file_type=kind,
        payload=data,
        filename=f"documents/{uuid4().hex}/{name}",
    )
    transaction.on_commit(lambda: process(job.pk))
    return doc


def process(job_id):
    job = RevisionWork.objects.filter(pk=job_id, cleanup=False).first()
    if job is None or job.payload is None:
        return
    intended = Document.objects.filter(
        pk=job.document_id, user_id=job.owner_id, revision=job.revision
    ).exclude(ingestion_status="ready")
    intended.filter(ingestion_status="failed").update(
        ingestion_status="processing", failure_reason=""
    )
    title = intended.values_list("title", flat=True).first()
    if title is None:
        return
    try:
        data = bytes(job.payload)
        chunks = chunk_text(upload_text(data, job.file_type))
        texts = [f"[{title}]: {chunk}" for chunk in chunks]
        model = get_embedding_model()
        embeddings = model.encode(texts, normalize_embeddings=True).tolist()
        with transaction.atomic():
            if not lock_document(job.document_id) or not intended.exists():
                return
            key = revision_key(job.document_id, job.revision)
            collection = get_user_collection(job.owner_id)
            for start in range(0, len(texts), 128):
                batch = texts[start : start + 128]
                collection.upsert(
                    ids=[f"{key}:{i}" for i in range(start, start + len(batch))],
                    documents=batch,
                    embeddings=embeddings[start : start + len(batch)],
                    metadatas=[
                        {
                            "doc_id": job.document_id,
                            "revision": job.revision,
                            "revision_key": key,
                            "title": title,
                        }
                        for _ in batch
                    ],
                )
            path = Path(default_storage.path(job.filename))
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = Path(str(path) + ".part")
            temporary.write_bytes(data)
            os.replace(temporary, path)
            intended.update(
                active_revision=job.revision,
                chunk_count=len(texts),
                file=job.filename,
                file_type=job.file_type,
                ingestion_status="ready",
                failure_reason="",
            )
            RevisionWork.objects.filter(pk=job.pk).update(payload=None)
            RevisionWork.objects.filter(document_id=job.document_id).exclude(
                pk=job.pk
            ).update(cleanup=True, payload=None)
    except Exception:
        intended.update(
            ingestion_status="failed",
            failure_reason="Indexing failed. Retry this revision.",
        )
        return
    cleanup_document(job.document_id)


def cleanup_document(doc_id):
    for pk in RevisionWork.objects.filter(document_id=doc_id, cleanup=True).values_list(
        "pk", flat=True
    ):
        cleanup_one(pk)


@transaction.atomic
def cleanup_one(pk):
    # Acquire a writer lock before touching external stores. Repeated deletes are safe.
    if not RevisionWork.objects.filter(pk=pk, cleanup=True).update(cleanup=True):
        return
    work = RevisionWork.objects.get(pk=pk)
    try:
        if work.filename and not Document.objects.filter(file=work.filename).exists():
            default_storage.delete(work.filename)
            if work.revision:
                default_storage.delete(work.filename + ".part")
        collection = get_user_collection(work.owner_id)
        collection.delete(where=vector_filter(work))
    except Exception:
        return
    work.delete()


def backfill_legacy(job):
    count = len(
        get_user_collection(job.owner_id).get(where=vector_filter(job), include=[])[
            "ids"
        ]
    )
    digest = ""
    if job.filename and default_storage.exists(job.filename):
        with default_storage.open(job.filename, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    Document.objects.filter(pk=job.document_id, revision=0).update(
        content_hash=digest, chunk_count=count
    )
