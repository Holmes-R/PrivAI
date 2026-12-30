"""Release abandoned quota reservations so their capacity can be reused."""

from django.core.management.base import BaseCommand

from billing_app.services import recover_expired_reservations


class Command(BaseCommand):
    help = 'Release expired reserved quota reservations.'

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
            released = recover_expired_reservations()
            self.stdout.write(f'Released {released} expired quota reservation(s).')
            return
        import time

        try:
            while True:
                released = recover_expired_reservations()
                if released:
                    self.stdout.write(
                        f'Released {released} expired quota reservation(s).'
                    )
                time.sleep(max(1.0, options['interval']))
        except KeyboardInterrupt:
            return
