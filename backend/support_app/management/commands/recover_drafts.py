"""Settle drafts left generating by a crashed web or worker process."""

from django.core.management.base import BaseCommand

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

    def handle(self, *args, **options):
        updated = discover_interrupted_drafts(
            older_than_minutes=options['older_than_minutes']
        )
        self.stdout.write(f'Settled {updated} interrupted draft(s).')
