from time import monotonic

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from document_app.generation import GenerationError, GenerationInput, generate


class Command(BaseCommand):
    help = "Verify the selected generation provider with synthetic text."

    def add_arguments(self, parser):
        parser.add_argument("--mode", choices=["local", "cloud"], required=True)

    def handle(self, mode, **options):
        try:
            generate(
                mode,
                lambda: GenerationInput(
                    "Name the sample color.", "The sample is violet."
                ),
                monotonic() + settings.GENERATION_TIMEOUT_SECONDS,
            )
        except GenerationError as exc:
            raise CommandError(exc.outcome) from None
        self.stdout.write(f"{mode}: success")
