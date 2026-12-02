from django.core.management.base import BaseCommand, CommandError

from document_app.lifecycle import (
    backfill_legacy as inventory_legacy,
    cleanup_one,
    process,
)
from document_app.models import RevisionWork


class Command(BaseCommand):
    help = "Retry pending ingestion and cleanup. Optionally inventory revision-zero files and chunks."

    def add_arguments(self, parser):
        parser.add_argument("--backfill-legacy", action="store_true")

    def handle(self, backfill_legacy=False, **options):
        errors = 0
        for job in RevisionWork.objects.defer("payload").order_by("pk").iterator():
            try:
                if job.cleanup:
                    cleanup_one(job.pk)
                    errors += RevisionWork.objects.filter(
                        pk=job.pk, cleanup=True
                    ).exists()
                elif job.revision == 0 and backfill_legacy:
                    inventory_legacy(job)
                elif job.revision:
                    process(job.pk)
                    errors += RevisionWork.objects.filter(
                        pk=job.pk, cleanup=False, payload__isnull=False
                    ).exists()
            except Exception:
                errors += 1
        if errors:
            raise CommandError(f"{errors} document operations remain pending.")
