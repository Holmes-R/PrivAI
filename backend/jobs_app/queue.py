"""PostgreSQL-backed durable job queue.

Claims use ``FOR UPDATE SKIP LOCKED`` on PostgreSQL so concurrent workers never
hand out the same job. SQLite (development and CI) uses a transactional
compare-and-set with the same semantics. Every claim gets a UUID token and a
lease; only the current token may heartbeat, complete or fail the job.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Job

QUEUED = Job.STATUS_QUEUED
CLAIMED = Job.STATUS_CLAIMED
RUNNING = Job.STATUS_RUNNING
SUCCEEDED = Job.STATUS_SUCCEEDED
FAILED = Job.STATUS_FAILED


def _safe_error(error):
    if isinstance(error, str):
        return error[:2000]
    name = type(error).__name__
    text = str(error) or ''
    # Domain exceptions use fixed messages. Unexpected messages can contain
    # document or provider fragments, so keep only the exception class.
    if type(error).__module__.startswith('knowledge_app') and text:
        return f'{name}: {text}'[:2000]
    return name[:2000]


def enqueue(
    organization,
    job_type,
    payload,
    *,
    priority=0,
    max_attempts=None,
    dedupe_key=None,
):
    """Create a queued job, or return the existing one for a dedupe key."""
    values = {
        'organization': organization,
        'job_type': job_type,
        'payload': payload,
        'priority': priority,
        'max_attempts': max_attempts or settings.JOB_MAX_ATTEMPTS,
        'next_attempt_at': None,
        'dedupe_key': dedupe_key,
    }
    if dedupe_key:
        existing = Job.objects.filter(
            organization=organization,
            job_type=job_type,
            dedupe_key=dedupe_key,
        ).first()
        if existing:
            return existing
    try:
        return Job.objects.create(**values)
    except IntegrityError:
        return Job.objects.get(
            organization=organization,
            job_type=job_type,
            dedupe_key=dedupe_key,
        )


def _claim_sql(now, lease_until, token, job_types):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            WITH candidate AS (
                SELECT id FROM jobs
                WHERE status = %s
                  AND job_type = ANY(%s)
                  AND attempts < max_attempts
                  AND (next_attempt_at IS NULL OR next_attempt_at <= %s)
                ORDER BY priority ASC, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE jobs
            SET status = %s,
                attempts = jobs.attempts + 1,
                claim_token = %s,
                lease_until = %s,
                heartbeat_at = %s,
                started_at = COALESCE(jobs.started_at, %s),
                updated_at = %s
            FROM candidate
            WHERE jobs.id = candidate.id
            RETURNING jobs.id
            """,
            [
                QUEUED,
                list(job_types),
                now,
                CLAIMED,
                str(token),
                lease_until,
                now,
                now,
                now,
            ],
        )
        row = cursor.fetchone()
    return row[0] if row else None


def _claim_sqlite(job_types):
    now = timezone.now()
    lease_until = now + timedelta(seconds=settings.JOB_LEASE_SECONDS)
    token = uuid.uuid4()
    with transaction.atomic():
        candidates = (
            Job.objects.select_for_update()
            .filter(status=QUEUED, job_type__in=job_types)
            .filter(
                Q(next_attempt_at__isnull=True)
                | Q(next_attempt_at__lte=now)
            )
            .order_by('priority', 'created_at')[:50]
        )
        candidate = next(
            (job for job in candidates if job.attempts < job.max_attempts),
            None,
        )
        if candidate is None:
            return None
        updated = Job.objects.filter(
            pk=candidate.pk, status=QUEUED
        ).update(
            status=CLAIMED,
            attempts=candidate.attempts + 1,
            claim_token=token,
            lease_until=lease_until,
            heartbeat_at=now,
            started_at=candidate.started_at or now,
            updated_at=now,
        )
        if not updated:
            return None
    return Job.objects.filter(pk=candidate.pk).first()


def claim(job_types):
    """Claim one queued job from the given partitions, or return ``None``."""
    job_types = tuple(job_types)
    if connection.vendor == 'postgresql':
        now = timezone.now()
        lease_until = now + timedelta(seconds=settings.JOB_LEASE_SECONDS)
        token = uuid.uuid4()
        job_id = _claim_sql(now, lease_until, token, job_types)
        return Job.objects.filter(pk=job_id).first() if job_id else None
    return _claim_sqlite(job_types)


def mark_running(job):
    now = timezone.now()
    updated = Job.objects.filter(
        pk=job.pk, claim_token=job.claim_token
    ).update(
        status=RUNNING,
        heartbeat_at=now,
        lease_until=now + timedelta(seconds=settings.JOB_LEASE_SECONDS),
        updated_at=now,
    )
    if updated:
        job.status = RUNNING
    return bool(updated)


def heartbeat(job, *, progress=None, message=None):
    now = timezone.now()
    updates = {
        'heartbeat_at': now,
        'lease_until': now + timedelta(seconds=settings.JOB_LEASE_SECONDS),
        'updated_at': now,
    }
    if progress is not None:
        updates['progress_percent'] = max(0, min(100, int(progress)))
    if message is not None:
        updates['progress_message'] = message[:500]
    updated = Job.objects.filter(
        pk=job.pk, claim_token=job.claim_token
    ).update(**updates)
    if updated:
        for key, value in updates.items():
            setattr(job, key, value)
    return bool(updated)


def succeed(job, *, result=None, message=''):
    now = timezone.now()
    return Job.objects.filter(
        pk=job.pk, claim_token=job.claim_token
    ).update(
        status=SUCCEEDED,
        result=result or {},
        progress_percent=100,
        progress_message=message[:500],
        finished_at=now,
        lease_until=None,
        error_message='',
        updated_at=now,
    )


def fail(job, error, *, retry=None):
    """Record a failed attempt; requeue with backoff unless exhausted."""
    now = timezone.now()
    retryable = True if retry is None else bool(retry)
    if retryable and job.attempts < job.max_attempts:
        delay = min(
            settings.JOB_RETRY_BACKOFF_SECONDS * (2 ** max(0, job.attempts - 1)),
            settings.JOB_RETRY_BACKOFF_MAX_SECONDS,
        )
        return Job.objects.filter(
            pk=job.pk, claim_token=job.claim_token
        ).update(
            status=QUEUED,
            error_message=_safe_error(error),
            next_attempt_at=now + timedelta(seconds=delay),
            claim_token=None,
            lease_until=None,
            heartbeat_at=None,
            updated_at=now,
        )
    return Job.objects.filter(
        pk=job.pk, claim_token=job.claim_token
    ).update(
        status=FAILED,
        error_message=_safe_error(error),
        finished_at=now,
        claim_token=None,
        lease_until=None,
        next_attempt_at=None,
        updated_at=now,
    )


def recover_expired(now=None):
    """Return expired leases to the queue, or fail exhausted jobs.

    Returns ``(requeued, failed)`` counts.
    """
    now = now or timezone.now()
    expired = Job.objects.filter(
        status__in=[CLAIMED, RUNNING], lease_until__lt=now
    )
    requeued = 0
    failed = 0
    for job in expired.iterator():
        if job.attempts >= job.max_attempts:
            job.status = FAILED
            job.error_message = 'Worker lease expired after the final attempt.'
            job.finished_at = now
            failed += 1
        else:
            job.status = QUEUED
            job.error_message = 'Worker lease expired; the job was requeued.'
            job.next_attempt_at = now
            requeued += 1
        job.claim_token = None
        job.lease_until = None
        job.heartbeat_at = None
        job.save(
            update_fields=[
                'status',
                'error_message',
                'next_attempt_at',
                'claim_token',
                'lease_until',
                'heartbeat_at',
                'finished_at',
                'updated_at',
            ]
        )
    return requeued, failed
