"""Redis messages carry only a SQL work ID. SQL owns delivery and execution state."""

from datetime import timedelta
from uuid import uuid4

from celery import shared_task
from django.conf import settings
from .uploads import InvalidUpload
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from kombu.exceptions import OperationalError

from . import lifecycle
from .models import Document, RevisionWork

MAX_ATTEMPTS = 3


def pending():
    return RevisionWork.objects.filter(Q(cleanup=True) | Q(payload__isnull=False))


def dispatch(pk):
    now = timezone.now()
    eligible = pending().filter(pk=pk, publish_after__lte=now).exclude(state="failed")
    eligible = eligible.filter(Q(lease_until__isnull=True) | Q(lease_until__lte=now))
    if not eligible.update(publish_after=now + timedelta(seconds=60)):
        return
    try:
        execute.apply_async(args=[pk], retry=False)
    except OperationalError:
        # The reconciler republishes even if the process dies between UPDATE and Redis.
        eligible = RevisionWork.objects.filter(pk=pk, claim_token__isnull=True)
        eligible.update(publish_after=timezone.now() + timedelta(seconds=5))


def dispatch_after_commit(pk):
    transaction.on_commit(lambda: dispatch(pk))


def queue_cleanup(jobs):
    ids = list(jobs.filter(cleanup=False).values_list("pk", flat=True))
    RevisionWork.objects.filter(pk__in=ids).update(
        cleanup=True,
        payload=None,
        state="queued",
        attempts=0,
        claim_token=None,
        lease_until=None,
        publish_after=timezone.now(),
        finished_at=None,
    )
    for pk in ids:
        dispatch_after_commit(pk)


@transaction.atomic
def fail(job, token, reason, permanent=False):
    now = timezone.now()
    terminal = permanent or job.attempts >= MAX_ATTEMPTS
    # Same lock order as replacement and publication.
    lifecycle.lock_document(job.document_id)
    changed = RevisionWork.objects.filter(pk=job.pk, claim_token=token).update(
        state="failed" if terminal else "queued",
        lease_until=None,
        claim_token=None,
        publish_after=now + timedelta(seconds=5 * job.attempts),
        finished_at=now if terminal else None,
    )
    if changed and terminal and not job.cleanup:
        Document.objects.filter(pk=job.document_id, revision=job.revision).update(
            ingestion_status="failed", failure_reason=reason
        )


@shared_task(ignore_result=True)
def execute(pk):
    now = timezone.now()
    eligible = (
        pending()
        .filter(pk=pk)
        .exclude(state="failed")
        .filter(Q(lease_until__isnull=True) | Q(lease_until__lte=now))
    )
    token = uuid4()
    if not eligible.filter(attempts__lt=MAX_ATTEMPTS).update(
        claim_token=token,
        attempts=F("attempts") + 1,
        state="running",
        publish_after=now,
        started_at=now,
        finished_at=None,
        completed_chunks=0,
        total_chunks=0,
        lease_until=now + timedelta(seconds=settings.INGEST_LEASE_SECONDS),
    ):
        expired = eligible.filter(attempts__gte=MAX_ATTEMPTS).first()
        if expired:
            fail(
                expired,
                expired.claim_token,
                "Worker retry limit reached.",
                permanent=True,
            )
        return
    job = RevisionWork.objects.defer("payload").filter(pk=pk, claim_token=token).first()
    if job is None:
        return
    try:
        if job.cleanup:
            lifecycle.cleanup_one(pk, token)
        else:
            lifecycle.process(pk, token)
    except InvalidUpload as exc:
        # upload_text raises fixed messages, never parser diagnostics.
        fail(job, token, exc.messages[0], permanent=True)
    except Exception:
        fail(job, token, "Indexing failed. Retry this revision.")


def recover(limit=100):
    now = timezone.now()
    ids = (
        pending()
        .exclude(state="failed")
        .filter(publish_after__lte=now)
        .filter(Q(lease_until__isnull=True) | Q(lease_until__lte=now))
        .order_by("publish_after", "pk")
        .values_list("pk", flat=True)[:limit]
    )
    for pk in list(ids):
        dispatch(pk)


def retry_revision(doc, jobs):
    """Requeue the current failed ingestion under the caller's document lock."""
    if not jobs.filter(state="failed", payload__isnull=False).update(
        attempts=0, state="queued", claim_token=None, lease_until=None, started_at=None, finished_at=None,
        completed_chunks=0, total_chunks=0, publish_after=timezone.now()
    ):
        return False
    doc.ingestion_status = "processing"
    doc.failure_reason = ""
    doc.save(update_fields=["ingestion_status", "failure_reason"])
    dispatch_after_commit(jobs.values_list("pk", flat=True).get())
    return True
