import json

from django.core.management.base import BaseCommand

from document_app import metrics


class Command(BaseCommand):
    help = "Print process metrics, including SQL-derived queue gauges, as JSON."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Clear process-local counters after printing the snapshot.",
        )

    def handle(self, *args, **options):
        self.stdout.write(json.dumps(metrics.snapshot(), indent=2, sort_keys=True))
        if options["reset"]:
            metrics.reset()
