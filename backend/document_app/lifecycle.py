import hashlib
from datetime import timedelta
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone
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
    from .tasks import dispatch_after_commit, queue_cleanup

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
        if doc.ingestion_status == "processing":
            dispatch_after_commit(current.pk)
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
    queue_cleanup(jobs)
    name = Path(file.name).name[-52:]
    job = RevisionWork.objects.create(
        document_id=doc.pk,
        owner_id=user.pk,
        revision=doc.revision,
        file_type=kind,
        payload=data,
        filename=f"documents/{uuid4().hex}/{name}",
    )
    dispatch_after_commit(job.pk)
    return doc


def vector_batches(doc_id, revision, title, chunks):
    key = revision_key(doc_id, revision)
    model = get_embedding_model()
    if revision:
        prefix = key + ":"
        metadata = {
            "doc_id": doc_id,
            "revision": revision,
            "revision_key": key,
            "title": title,
        }
    else:
        prefix = f"doc{doc_id}_c"
        metadata = {"document_id": doc_id, "title": title}
    for start in range(0, len(chunks), settings.INGEST_BATCH_SIZE):
        texts = [
            f"[{title}]: {chunk}"
            for chunk in chunks[start : start + settings.INGEST_BATCH_SIZE]
        ]
        yield (
            start,
            {
                "ids": [f"{prefix}{i}" for i in range(start, start + len(texts))],
                "documents": texts,
                "embeddings": model.encode(texts, normalize_embeddings=True).tolist(),
                "metadatas": [metadata for _ in texts],
            },
        )


def process(job_id, token):
    from .tasks import queue_cleanup

    owned = RevisionWork.objects.filter(pk=job_id, claim_token=token, cleanup=False)
    job = owned.first()
    if job is None or job.payload is None:
        return
    intended = Document.objects.filter(
        pk=job.document_id, user_id=job.owner_id, revision=job.revision
    )
    title = intended.values_list("title", flat=True).first()
    if title is None:
        return
    data = bytes(job.payload)
    chunks = chunk_text(upload_text(data, job.file_type))
    if not owned.update(total_chunks=len(chunks)):
        return
    collection = get_user_collection(job.owner_id)
    for start, batch in vector_batches(job.document_id, job.revision, title, chunks):
        with transaction.atomic():
            if (
                not lock_document(job.document_id)
                or not intended.exists()
                or not owned.update(
                    completed_chunks=start + len(batch["ids"]),
                    lease_until=timezone.now()
                    + timedelta(seconds=settings.INGEST_LEASE_SECONDS),
                )
            ):
                return
            collection.upsert(**batch)
    with transaction.atomic():
        if (
            not lock_document(job.document_id)
            or not intended.exists()
            or not owned.update(
                state="complete",
                claim_token=None,
                lease_until=None,
                finished_at=timezone.now(),
                payload=None,
            )
        ):
            return
        # A previous attempt may have died after writing this unpublished, unique key.
        if default_storage.exists(job.filename):
            default_storage.delete(job.filename)
        actual = default_storage.save(job.filename, ContentFile(data))
        intended.update(
            active_revision=job.revision,
            chunk_count=len(chunks),
            file=actual,
            file_type=job.file_type,
            ingestion_status="ready",
            failure_reason="",
        )
        RevisionWork.objects.filter(pk=job.pk).update(filename=actual)
        queue_cleanup(
            RevisionWork.objects.filter(document_id=job.document_id).exclude(pk=job.pk)
        )


@transaction.atomic
def cleanup_one(pk, token):
    if not RevisionWork.objects.filter(pk=pk, claim_token=token, cleanup=True).update(
        cleanup=True
    ):
        return
    work = RevisionWork.objects.get(pk=pk)
    if work.filename and not Document.objects.filter(file=work.filename).exists():
        default_storage.delete(work.filename)
        if work.revision:
            default_storage.delete(work.filename + ".part")
    get_user_collection(work.owner_id).delete(where=vector_filter(work))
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
