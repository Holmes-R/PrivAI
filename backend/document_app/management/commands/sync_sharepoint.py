from time import sleep

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from document_app.models import SharePointLibrary
from document_app.sharepoint import sync_page


class Command(BaseCommand):
    help = "Process one due delta page per connector, or poll continuously."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, watch=False, **options):
        while True:
            close_old_connections()
            for pk in list(
                SharePointLibrary.objects.filter(
                    next_run__lte=timezone.now()
                ).values_list("pk", flat=True)
            ):
                sync_page(pk)
            if not watch:
                return
            sleep(2)
