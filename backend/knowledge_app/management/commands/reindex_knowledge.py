"""Reindex knowledge revisions and rebuild embeddings.

Embeds are always rebuilt from the stored original (or article text); old
vectors are never copied between embedding models.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from jobs_app import queue
from jobs_app.models import Job
from knowledge_app.ingestion import pipeline
from knowledge_app.models import KnowledgeDocument


class Command(BaseCommand):
    help = 'Queue or run embedding rebuilds for existing knowledge revisions.'

    def add_arguments(self, parser):
        parser.add_argument('--organization', help='Limit to one organization id.')
        parser.add_argument(
            '--document', action='append', default=[], help='Limit to document ids.'
        )
        parser.add_argument(
            '--all-revisions',
            action='store_true',
            help='Rebuild every revision, not only the latest.',
        )
        parser.add_argument('--limit', type=int, default=500)
        parser.add_argument(
            '--include-archived',
            action='store_true',
            help='Include archived documents.',
        )
        parser.add_argument(
            '--run-now',
            action='store_true',
            help='Process immediately instead of queueing jobs.',
        )
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        queryset = KnowledgeDocument.objects.select_related('organization')
        if options['organization']:
            queryset = queryset.filter(organization_id=options['organization'])
        if options['document']:
            queryset = queryset.filter(pk__in=options['document'])
        if not options['include_archived']:
            queryset = queryset.exclude(
                approval_status=KnowledgeDocument.APPROVAL_ARCHIVED
            )
        queued = 0
        skipped = 0
        processed = 0
        for document in queryset[: options['limit']]:
            revisions = document.revisions.order_by('-revision')
            if not options['all_revisions']:
                revisions = revisions[:1]
            for revision in revisions:
                if not revision.file and not (revision.extracted_text or '').strip():
                    skipped += 1
                    self.stderr.write(
                        f'Skipped {document.id} r{revision.revision}: no original.'
                    )
                    continue
                if options['dry_run']:
                    queued += 1
                    continue
                if options['run_now']:
                    result = pipeline.process_revision(
                        document, revision, force=True
                    )
                    processed += 1
                    self.stdout.write(
                        f'Processed {document.id} r{revision.revision}: '
                        f'{result.get("status")}'
                    )
                else:
                    queue.enqueue(
                        document.organization,
                        Job.TYPE_REBUILD_EMBEDDINGS,
                        {
                            'document_id': str(document.id),
                            'revision_id': str(revision.id),
                        },
                    )
                    queued += 1
        if options['dry_run']:
            self.stdout.write(f'Would queue {queued} revision(s); skipped {skipped}.')
        else:
            self.stdout.write(
                f'Queued {queued}, processed {processed}, skipped {skipped}.'
            )
