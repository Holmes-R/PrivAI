"""Copy active Chroma passages into the PostgreSQL lexical index in bounded pages."""

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from document_app.lexical import save_batch
from document_app.models import Document
from document_app.vector_store import get_user_collection


class Command(BaseCommand):
    help = "Backfill SQL search passages from existing active vector revisions."

    def add_arguments(self, parser):
        parser.add_argument("--document", type=int)
        parser.add_argument("--batch-size", type=int, default=100)

    def handle(self, document=None, batch_size=100, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required.")
        if not 1 <= batch_size <= 1000:
            raise CommandError("Batch size must be between 1 and 1000.")
        documents = Document.objects.exclude(active_revision=None).order_by("pk")
        if document:
            documents = documents.filter(pk=document)
        completed = 0
        for doc in documents.iterator():
            where = (
                {"document_id": doc.pk}
                if doc.active_revision == 0
                else {"revision_key": f"{doc.pk}:{doc.active_revision}"}
            )
            offset = 0
            superseded = False
            try:
                collection = get_user_collection(doc.user_id)
                while True:
                    result = collection.get(
                        where=where,
                        include=["documents", "metadatas"],
                        limit=batch_size,
                        offset=offset,
                    )
                    ids = result["ids"]
                    if not ids:
                        break
                    with transaction.atomic():
                        current = Document.objects.select_for_update().get(pk=doc.pk)
                        if current.active_revision != doc.active_revision:
                            superseded = True
                            break
                        save_batch(
                            doc.pk,
                            doc.active_revision,
                            {
                                "ids": ids,
                                "documents": result["documents"],
                                "metadatas": result["metadatas"],
                            },
                        )
                    offset += len(ids)
                if superseded:
                    continue
                if doc.chunk_count is not None and offset != doc.chunk_count:
                    raise ValueError("Incomplete index")
                completed += 1
            except Exception:
                raise CommandError(
                    f"Backfill stopped at document {doc.pk} after {completed} complete documents. Retry after repair."
                ) from None
        self.stdout.write(f"Backfilled {completed} active documents.")
