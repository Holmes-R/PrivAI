from django.core.management.base import BaseCommand, CommandError

from document_app.lifecycle import vector_batches
from document_app.models import Document
from django.conf import settings
from document_app.uploads import upload_text
from document_app.utils import chunk_text, extract_text_from_file
from document_app.vector_store import server_client


class Command(BaseCommand):
    help = "Offline rebuild of active revisions into an empty, separate Chroma server."

    def add_arguments(self, parser):
        parser.add_argument("--target-host", required=True)
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--ssl", action="store_true")

    def handle(self, target_host, port, ssl, **options):
        client = server_client(target_host, port, ssl)
        if client.count_collections():
            raise CommandError("Rebuild requires an empty target database.")
        count = 0
        for doc in Document.objects.exclude(active_revision=None).iterator():
            try:
                if doc.chunk_count == 0:
                    continue
                if doc.active_revision == 0:
                    text = extract_text_from_file(doc.file, doc.file_type)
                else:
                    with doc.file.open("rb") as file:
                        text = upload_text(
                            file.read(settings.DOCUMENT_MAX_BYTES + 1), doc.file_type
                        )
                chunks = chunk_text(text)
                if doc.chunk_count is not None and len(chunks) != doc.chunk_count:
                    raise ValueError
                if doc.chunk_count != 0 and not chunks:
                    raise ValueError
                collection = client.get_or_create_collection(name=f"user_{doc.user_id}")
                for _, batch in vector_batches(
                    doc.pk, doc.active_revision, doc.title, chunks
                ):
                    collection.upsert(**batch)
                count += 1
            except Exception:
                raise CommandError(
                    f"Rebuild incomplete at document {doc.pk}. Keep serving the original index."
                ) from None
        self.stdout.write(f"Rebuilt {count} active documents.")
