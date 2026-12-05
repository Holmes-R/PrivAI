"""Recover jobs whose worker lease expired."""

from django.core.management.base import BaseCommand

from jobs_app import queue


class Command(BaseCommand):
    help = 'Requeue expired job leases and fail exhausted jobs.'

    def add_arguments(self, parser):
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
            requeued, failed = queue.recover_expired()
            self.stdout.write(
                f'Requeued {requeued} job(s); failed {failed} exhausted job(s).'
            )
            return
        import time

        try:
            while True:
                requeued, failed = queue.recover_expired()
                if requeued or failed:
                    self.stdout.write(
                        f'Requeued {requeued}; failed {failed}.'
                    )
                time.sleep(max(1.0, options['interval']))
        except KeyboardInterrupt:
            return
