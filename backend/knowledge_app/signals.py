"""Persist cleanup work independently of the deleted document row."""

from __future__ import annotations

from django.db.models.signals import pre_delete
from django.dispatch import receiver

from jobs_app import queue
from jobs_app.models import Job

from .models import KnowledgeDocument


@receiver(pre_delete, sender=KnowledgeDocument)
def enqueue_document_cleanup(sender, instance, **kwargs):
    """Queue file and index cleanup before the row and its cascade disappear.

    The job payload carries the paths and ids, so retries do not depend on the
    deleted document. Organization deletion cascades the job away with the
    tenant, which is the intended boundary.
    """
    revision_ids = list(
        instance.revisions.values_list('id', flat=True)
    )
    files = [
        name
        for name in instance.revisions.values_list('file', flat=True)
        if name
    ]
    organization = instance.organization
    if files:
        queue.enqueue(
            organization,
            Job.TYPE_CLEANUP_FILE,
            {
                'document_id': str(instance.id),
                'revision_ids': [str(value) for value in revision_ids],
                'files': files,
            },
        )
    if revision_ids:
        queue.enqueue(
            organization,
            Job.TYPE_CLEANUP_INDEX,
            {
                'document_id': str(instance.id),
                'revision_ids': [str(value) for value in revision_ids],
            },
        )
