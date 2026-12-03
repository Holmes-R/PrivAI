"""Queryset helpers that keep list/detail responses to a constant query count."""

from django.db.models import Exists, OuterRef, Subquery

from .models import RevisionWork


def with_job_state(queryset):
    """Annotate the current revision's job without touching Chroma.

    Each annotation is a correlated subquery on the small ``RevisionWork``
    table, so a page of documents is still one SQL query.
    """
    current_job = RevisionWork.objects.filter(
        document_id=OuterRef("pk"),
        revision=OuterRef("revision"),
        cleanup=False,
    )
    return queryset.annotate(
        job_state=Subquery(current_job.values("state")[:1]),
        job_completed_chunks=Subquery(current_job.values("completed_chunks")[:1]),
        job_total_chunks=Subquery(current_job.values("total_chunks")[:1]),
        job_retryable=Exists(
            current_job.filter(state="failed", payload__isnull=False)
        ),
    )
