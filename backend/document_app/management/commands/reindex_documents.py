from django.core.management.base import BaseCommand

from document_app.chunking import CHUNK_FORMAT
from document_app.lifecycle import enqueue_reindex
from document_app.models import Document, RevisionWork
from document_app.tasks import execute


class Command(BaseCommand):
    help = (
        "Queue a fresh, structure-aware revision for documents indexed with an "
        "older chunk format. The active revision keeps serving until publish."
    )

    def add_arguments(self, parser):
        parser.add_argument("--document", type=int, help="Only this document id.")
        parser.add_argument("--user", type=int, help="Only this owner id.")
        parser.add_argument(
            "--all",
            action="store_true",
            help="Reindex every document, including the current chunk format.",
        )
        parser.add_argument("--limit", type=int, default=0, help="Stop after N documents.")
        parser.add_argument(
            "--run",
            action="store_true",
            help="Execute each queued job synchronously instead of waiting for Celery.",
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="List documents without queueing."
        )

    def handle(self, document=None, user=None, all=False, limit=0, run=False, dry_run=False, **options):
        queryset = Document.objects.exclude(file="").exclude(file__isnull=True)
        if document is not None:
            queryset = queryset.filter(pk=document)
        if user is not None:
            queryset = queryset.filter(user_id=user)
        if not all:
            queryset = queryset.filter(chunk_format__lt=CHUNK_FORMAT)
        queryset = queryset.order_by("pk")
        if limit:
            queryset = queryset[:limit]

        queued = 0
        for doc in queryset.iterator():
            label = f"{doc.pk} ({doc.title}, format {doc.chunk_format})"
            if dry_run:
                self.stdout.write(f"would reindex {label}")
                continue
            try:
                result = enqueue_reindex(doc)
            except ValueError as exc:
                self.stderr.write(f"skipped {label}: {exc}")
                continue
            if result is None:
                self.stderr.write(f"skipped {label}: file unavailable")
                continue
            queued += 1
            if run:
                result.refresh_from_db()
                job = RevisionWork.objects.filter(
                    document_id=result.pk,
                    revision=result.revision,
                    cleanup=False,
                ).first()
                if job is not None:
                    execute(job.pk)
            self.stdout.write(f"queued {label} as revision {result.revision}")
        self.stdout.write(f"Queued {queued} document(s).")
