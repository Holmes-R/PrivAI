import hashlib
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .chunking import CHUNK_FORMAT, chunk_blocks
from .models import Document, DocumentText, RevisionWork, SearchPassage
from .lexical import save_batch
from .uploads import read_upload, upload_blocks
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
def submit(user, values, pk=None, *, force_reindex=False, sharepoint_item=None):
    from .tasks import dispatch_after_commit, queue_cleanup

    values = values.copy()
    file = values.pop("file", None)
    from auth_app.models import Workspace
    from auth_app.workspaces import can_edit, personal_workspace
    from rest_framework.exceptions import PermissionDenied
    if pk is None:
        ws_id = values.get("workspace_id")
        workspace = Workspace.objects.filter(pk=ws_id).first() if ws_id else personal_workspace(user)
        if not workspace or not can_edit(user, workspace):
            raise PermissionDenied()
        doc = Document(user=user, workspace=workspace, sharepoint_item=sharepoint_item)
    else:
        lock_document(pk)
        doc = Document.objects.get(pk=pk)
        if doc.sharepoint_item_id and not force_reindex and doc.sharepoint_item != sharepoint_item:
            raise PermissionDenied()
        if (not force_reindex and not can_edit(user, doc.workspace)) or values.get("workspace_id", doc.workspace_id) != doc.workspace_id:
            raise PermissionDenied()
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
                owner_id=doc.user_id,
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
        not force_reindex
        and current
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
    if doc.sharepoint_item_id:
        from .models import SharePointItem
        SharePointItem.objects.filter(pk=doc.sharepoint_item_id).update(local_revision=doc.revision)
    # Keep the previous active revision readable until the new one is published.
    jobs = RevisionWork.objects.filter(document_id=doc.pk, cleanup=False)
    if doc.active_revision is not None:
        jobs = jobs.exclude(revision=doc.active_revision)
    queue_cleanup(jobs)
    name = Path(file.name).name[-52:]
    job = RevisionWork.objects.create(
        document_id=doc.pk,
        owner_id=doc.user_id,
        revision=doc.revision,
        file_type=kind,
        payload=data,
        filename=f"documents/{uuid4().hex}/{name}",
    )
    dispatch_after_commit(job.pk)
    return doc


def enqueue_reindex(doc):
    """Queue a fresh revision of an already stored document.

    The active revision keeps serving until the new one is published, so the
    reindex command is safe to run while users are asking questions.
    """
    if not doc.file or doc.file_type not in {"pdf", "txt", "docx"}:
        return None
    try:
        with doc.file.open("rb") as stream:
            data = stream.read(settings.DOCUMENT_MAX_BYTES + 1)
    except (FileNotFoundError, OSError):
        return None
    if len(data) > settings.DOCUMENT_MAX_BYTES:
        raise ValueError("Document exceeds the upload size limit.")
    name = Path(doc.file.name).name[-100:] or f"document.{doc.file_type}"
    upload = SimpleUploadedFile(name, data)
    return submit(
        doc.user,
        {"title": doc.title, "file_type": doc.file_type, "file": upload},
        doc.pk,
        force_reindex=True,
    )


def vector_batches(doc_id, revision, title, chunks, model=None):
    key = revision_key(doc_id, revision)
    model = model or get_embedding_model()
    for start in range(0, len(chunks), settings.INGEST_BATCH_SIZE):
        batch = chunks[start : start + settings.INGEST_BATCH_SIZE]
        texts = [chunk.embedding_text(title) for chunk in batch]
        metadatas = []
        for chunk in batch:
            if revision:
                metadata = {
                    # New revisions deliberately omit ``document_id`` so a
                    # legacy revision-0 cleanup cannot delete them.
                    "doc_id": doc_id,
                    "revision": revision,
                    "revision_key": key,
                    "title": title,
                    "chunk_id": chunk.chunk_id,
                    "ordinal": chunk.ordinal,
                    "content_type": chunk.kind,
                }
                if chunk.page is not None:
                    metadata["page"] = chunk.page
                if chunk.section:
                    metadata["section"] = chunk.section
            else:
                metadata = {
                    "document_id": doc_id,
                    "title": title,
                    "chunk_id": chunk.chunk_id,
                }
            metadatas.append(metadata)
        yield (
            start,
            {
                "ids": [chunk.chunk_id for chunk in batch],
                "documents": texts,
                "embeddings": model.encode(texts, normalize_embeddings=True).tolist(),
                "metadatas": metadatas,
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
    model = get_embedding_model()
    blocks = upload_blocks(data, job.file_type)
    extracted_text = "\n\n".join(block.text for block in blocks).strip()
    max_tokens = getattr(model, "max_seq_length", None) or settings.EMBEDDING_MAX_TOKENS
    chunks = chunk_blocks(
        blocks,
        document_id=job.document_id,
        revision=job.revision,
        title=title,
        tokenizer=getattr(model, "tokenizer", None),
        max_tokens=max_tokens,
        overlap_tokens=settings.CHUNK_OVERLAP_TOKENS,
    )
    if not chunks:
        raise ValueError("No chunkable text.")
    if not owned.update(total_chunks=len(chunks)):
        return
    collection = get_user_collection(job.owner_id)
    for start, batch in vector_batches(
        job.document_id, job.revision, title, chunks, model=model
    ):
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
            save_batch(job.document_id, job.revision, batch)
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
            chunk_format=CHUNK_FORMAT,
        )
        DocumentText.objects.update_or_create(
            document_id=job.document_id,
            revision=job.revision,
            defaults={
                "text": extracted_text,
                "word_count": len(extracted_text.split()),
            },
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
    DocumentText.objects.filter(
        document_id=work.document_id, revision=work.revision
    ).delete()
    SearchPassage.objects.filter(document_id=work.document_id, revision=work.revision).delete()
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
