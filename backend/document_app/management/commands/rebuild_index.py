from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from document_app.chunking import chunk_blocks
from document_app.lifecycle import vector_batches
from document_app.models import Document
from document_app.uploads import upload_blocks
from document_app.vector_store import get_embedding_model, server_client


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
        model = get_embedding_model()
        max_tokens = (
            getattr(model, "max_seq_length", None) or settings.EMBEDDING_MAX_TOKENS
        )
        for doc in Document.objects.exclude(active_revision=None).iterator():
            try:
                with doc.file.open("rb") as file:
                    data = file.read(settings.DOCUMENT_MAX_BYTES + 1)
                chunks = chunk_blocks(
                    upload_blocks(data, doc.file_type),
                    document_id=doc.pk,
                    revision=doc.active_revision,
                    title=doc.title,
                    tokenizer=getattr(model, "tokenizer", None),
                    max_tokens=max_tokens,
                    overlap_tokens=settings.CHUNK_OVERLAP_TOKENS,
                )
                if not chunks:
                    raise ValueError
                collection = client.get_or_create_collection(
                    name=f"user_{doc.user_id}",
                    metadata={"hnsw:space": settings.RETRIEVAL_METRIC},
                )
                for _, batch in vector_batches(
                    doc.pk, doc.active_revision, doc.title, chunks, model=model
                ):
                    collection.upsert(**batch)
                count += 1
            except Exception:
                raise CommandError(
                    f"Rebuild incomplete at document {doc.pk}. Keep serving the original index."
                ) from None
        self.stdout.write(f"Rebuilt {count} active documents.")
