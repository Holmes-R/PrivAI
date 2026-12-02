import json as jsonlib
from pathlib import Path

from django.core.management.base import BaseCommand

from document_app.evaluation.runner import markdown_report, run_all


class Command(BaseCommand):
    help = "Evaluate retrieval and citations on the synthetic corpus."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", help="Emit JSON.")
        parser.add_argument(
            "--no-calibration",
            action="store_true",
            help="Skip the cutoff sweep.",
        )
        parser.add_argument("--output", help="Write the report to this path.")
        parser.add_argument(
            "--scope",
            choices=("global", "document"),
            default="global",
            help="Search across all documents or only the question's document.",
        )

    def handle(self, json=False, no_calibration=False, output=None, scope="global", **options):
        result = run_all(
            include_calibration=not no_calibration, scope=scope
        )
        text = jsonlib.dumps(result, indent=2) if json else markdown_report(result)
        if output:
            Path(output).write_text(text, encoding="utf-8")
        self.stdout.write(text)
