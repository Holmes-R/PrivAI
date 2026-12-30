"""Run periodic B2B recovery scans in one supervised process."""

from __future__ import annotations

import signal
import threading

from django.core.management.base import BaseCommand

from billing_app.services import recover_expired_reservations
from jobs_app import queue
from jobs_app.runner import touch_healthcheck
from support_app.generation import discover_interrupted_drafts


class Command(BaseCommand):
    help = (
        'Requeue expired job leases, settle interrupted drafts and release '
        'expired quota reservations.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--older-than-minutes',
            type=int,
            default=10,
            help='Only settle drafts generating for longer than this.',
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

    def _scan(self, options):
        requeued, failed = queue.recover_expired()
        drafts = discover_interrupted_drafts(
            older_than_minutes=options['older_than_minutes']
        )
        quotas = recover_expired_reservations()
        return requeued, failed, drafts, quotas

    def _report(self, counts):
        requeued, failed, drafts, quotas = counts
        if any(counts):
            self.stdout.write(
                f'Requeued {requeued} job(s); failed {failed}; '
                f'settled {drafts} draft(s); released {quotas} quota '
                'reservation(s).'
            )

    def handle(self, *args, **options):
        if not options['watch']:
            self._report(self._scan(options))
            return

        stop_event = threading.Event()

        def stop(signum, frame):
            stop_event.set()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        while not stop_event.is_set():
            touch_healthcheck()
            try:
                self._report(self._scan(options))
            except Exception as error:
                # Keep the supervisor alive across transient database or
                # provider errors; the next scan retries.
                self.stderr.write(
                    f'Recovery scan failed: {type(error).__name__}'
                )
            stop_event.wait(max(1.0, options['interval']))
