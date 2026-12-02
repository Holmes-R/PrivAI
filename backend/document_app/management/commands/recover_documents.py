from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from document_app.lifecycle import backfill_legacy
from document_app.models import RevisionWork
from document_app.tasks import pending, recover


class Command(BaseCommand):
    help = "Republish due SQL jobs; use --watch for continuous broker recovery."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")
        parser.add_argument("--backfill-legacy", action="store_true", dest="inventory")
        parser.add_argument("--retry-failed-cleanup", action="store_true")

    def handle(
        self, watch=False, inventory=False, retry_failed_cleanup=False, **options
    ):
        if inventory:
            for job in RevisionWork.objects.filter(
                revision=0, cleanup=False
            ).iterator():
                backfill_legacy(job)
        if retry_failed_cleanup:
            pending().filter(cleanup=True, state="failed").update(
                state="queued", attempts=0, publish_after=timezone.now()
            )
        while True:
            close_old_connections()
            recover()
            if not watch:
                return
            sleep(5)
