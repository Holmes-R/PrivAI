"""Run a durable job worker."""

from __future__ import annotations

import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from jobs_app.runner import JobWorker, parse_queues


class Command(BaseCommand):
    help = (
        'Claim and process durable jobs. Run separate processes for '
        'ingestion and cleanup in production.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--queues',
            default='ingestion',
            help='Comma-separated groups: ingestion, embeddings, cleanup, '
            'maintenance, all.',
        )
        parser.add_argument(
            '--once',
            action='store_true',
            help='Drain currently available jobs and exit.',
        )
        parser.add_argument(
            '--max-jobs',
            type=int,
            default=None,
            help='Stop after this many jobs (with --once).',
        )
        parser.add_argument(
            '--poll-interval',
            type=float,
            default=None,
            help='Seconds between empty polls.',
        )

    def handle(self, *args, **options):
        try:
            job_types = parse_queues(options['queues'])
        except ValueError as error:
            raise CommandError(str(error))
        if options['poll_interval'] is not None:
            settings.JOB_POLL_INTERVAL_SECONDS = options['poll_interval']

        worker = JobWorker(job_types)
        if options['once']:
            processed = worker.run(max_jobs=options['max_jobs'])
            self.stdout.write(f'Processed {processed} job(s).')
            return

        stop_event = threading.Event()

        def stop(signum, frame):
            stop_event.set()

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        self.stdout.write(
            f'Worker listening for {", ".join(job_types)}. '
            'Press Ctrl+C to stop.'
        )
        worker.run_forever(stop_event=stop_event)
