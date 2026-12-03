"""Copy active Chroma passages to the PostgreSQL lexical index."""
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from document_app.lexical import save_batch
from document_app.models import Document
from document_app.vector_store import get_user_collection


class Command(BaseCommand):
    help = "Backfill SQL search passages from existing active vector revisions."

    def handle(self, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required.")
        count = 0
        for doc in Document.objects.exclude(active_revision=None).order_by("pk").iterator():
            where = ({"document_id": doc.pk} if doc.active_revision == 0
                     else {"revision_key": f"{doc.pk}:{doc.active_revision}"})
            try:
                result = get_user_collection(doc.user_id).get(
                    where=where, include=["documents", "metadatas"]
                )
                ids = result["ids"]
                if doc.chunk_count is not None and len(ids) != doc.chunk_count:
                    raise ValueError("Incomplete index")
                with transaction.atomic():
                    current = Document.objects.select_for_update().get(pk=doc.pk)
                    if current.active_revision != doc.active_revision:
                        continue
                    for start in range(0, len(ids), 100):
                        save_batch(doc.pk, doc.active_revision, {
                            "ids": ids[start:start + 100],
                            "documents": result["documents"][start:start + 100],
                            "metadatas": result["metadatas"][start:start + 100],
                        })
                count += 1
            except Exception:
                raise CommandError(f"Backfill stopped at document {doc.pk}. Retry after repair.") from None
        self.stdout.write(f"Backfilled {count} active documents.")
