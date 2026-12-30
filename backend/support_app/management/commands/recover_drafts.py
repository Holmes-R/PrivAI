"""Settle drafts left generating by a crashed web or worker process."""

from django.core.management.base import BaseCommand

from jobs_app.runner import touch_healthcheck
from support_app.generation import discover_interrupted_drafts


class Command(BaseCommand):
    help = 'Mark abandoned generating drafts as failed or partial.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--older-than-minutes',
            type=int,
            default=10,
            help='Only settle drafts older than this many minutes.',
        )
        parser.add_argument(
            '--watch',
            action='store_true',
            help='Keep running until interrupted.',
        )
        parser.add_argument(
            '--interval',
            type=float,
            default=30.0,
            help='Seconds between scans with --watch.',
        )

    def handle(self, *args, **options):
        if not options['watch']:
            updated = discover_interrupted_drafts(
                older_than_minutes=options['older_than_minutes']
            )
            self.stdout.write(f'Settled {updated} interrupted draft(s).')
            return
        import threading

        stop_event = threading.Event()
        try:
            while not stop_event.is_set():
                touch_healthcheck()
                updated = discover_interrupted_drafts(
                    older_than_minutes=options['older_than_minutes']
                )
                if updated:
                    self.stdout.write(
                        f'Settled {updated} interrupted draft(s).'
                    )
                stop_event.wait(max(1.0, options['interval']))
        except KeyboardInterrupt:
            return
