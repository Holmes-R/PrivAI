"""Tests for the durable PostgreSQL-backed job queue semantics."""

from datetime import timedelta
from pathlib import Path
import tempfile

from django.test import TestCase, override_settings
from django.utils import timezone

from core_app.models import Organization, User

from . import queue
from .models import Job
from .runner import JobWorker, touch_healthcheck


def make_org():
    user = User.objects.create_user(
        email='jobs@example.com',
        password='CorrectHorse9Battery',
        first_name='Job',
        last_name='Owner',
    )
    return Organization.objects.create_organization('Job Tenant', user)


class JobQueueTests(TestCase):
    def setUp(self):
        self.organization = make_org()

    def test_claim_is_exclusive_and_respects_partitions(self):
        cleanup = queue.enqueue(
            self.organization, Job.TYPE_CLEANUP_FILE, {'files': []}
        )
        first = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        self.assertIsNone(first)
        claimed = queue.claim((Job.TYPE_CLEANUP_FILE,))
        self.assertEqual(claimed.id, cleanup.id)
        self.assertEqual(claimed.status, Job.STATUS_CLAIMED)
        self.assertEqual(claimed.attempts, 1)
        self.assertIsNotNone(claimed.claim_token)
        self.assertIsNone(queue.claim((Job.TYPE_CLEANUP_FILE,)))

    def test_heartbeat_updates_lease_and_progress(self):
        job = queue.enqueue(self.organization, Job.TYPE_INGEST_DOCUMENT, {})
        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        self.assertTrue(queue.heartbeat(claimed, progress=42, message='Working'))
        claimed.refresh_from_db()
        self.assertEqual(claimed.progress_percent, 42)
        self.assertEqual(claimed.progress_message, 'Working')
        self.assertGreater(claimed.lease_until, timezone.now())
        self.assertFalse(
            queue.heartbeat(
                Job(pk=claimed.pk, claim_token=None)
            )
        )
        self.assertEqual(job.id, claimed.id)

    def test_success_requires_the_current_claim_token(self):
        queue.enqueue(self.organization, Job.TYPE_INGEST_DOCUMENT, {})
        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        stale = Job(pk=claimed.pk, claim_token=None)
        self.assertEqual(queue.succeed(stale), 0)
        self.assertEqual(queue.succeed(claimed, result={'ok': True}), 1)
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, Job.STATUS_SUCCEEDED)
        self.assertEqual(claimed.result, {'ok': True})

    def test_failure_requeues_with_backoff_then_exhausts(self):
        job = queue.enqueue(
            self.organization,
            Job.TYPE_INGEST_DOCUMENT,
            {},
            max_attempts=2,
        )
        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        queue.fail(claimed, RuntimeError('parser exploded'))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, Job.STATUS_QUEUED)
        self.assertEqual(claimed.attempts, 1)
        self.assertIsNotNone(claimed.next_attempt_at)
        self.assertEqual(claimed.error_message, 'RuntimeError')
        # Backoff is explicit: the job is not claimable yet.
        self.assertIsNone(queue.claim((Job.TYPE_INGEST_DOCUMENT,)))
        Job.objects.filter(pk=job.pk).update(
            next_attempt_at=timezone.now() - timedelta(seconds=1)
        )
        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        self.assertEqual(claimed.attempts, 2)
        queue.fail(claimed, RuntimeError('still broken'))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, Job.STATUS_FAILED)
        self.assertIsNone(claimed.claim_token)

    def test_recover_expired_leases(self):
        job = queue.enqueue(self.organization, Job.TYPE_INGEST_DOCUMENT, {})
        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        Job.objects.filter(pk=job.pk).update(
            lease_until=timezone.now() - timedelta(minutes=1)
        )
        requeued, failed = queue.recover_expired()
        self.assertEqual((requeued, failed), (1, 0))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, Job.STATUS_QUEUED)
        self.assertIsNone(claimed.claim_token)

        claimed = queue.claim((Job.TYPE_INGEST_DOCUMENT,))
        claimed.max_attempts = 1
        claimed.save(update_fields=['max_attempts'])
        Job.objects.filter(pk=job.pk).update(
            lease_until=timezone.now() - timedelta(minutes=1)
        )
        requeued, failed = queue.recover_expired()
        self.assertEqual((requeued, failed), (0, 1))
        claimed.refresh_from_db()
        self.assertEqual(claimed.status, Job.STATUS_FAILED)

    def test_dedupe_key_returns_the_same_job(self):
        first = queue.enqueue(
            self.organization,
            Job.TYPE_CLEANUP_FILE,
            {'files': ['a']},
            dedupe_key='cleanup-a',
        )
        second = queue.enqueue(
            self.organization,
            Job.TYPE_CLEANUP_FILE,
            {'files': ['a']},
            dedupe_key='cleanup-a',
        )
        self.assertEqual(first.id, second.id)
        self.assertEqual(Job.objects.count(), 1)

    def test_worker_refreshes_healthcheck_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'worker-heartbeat'
            with override_settings(JOB_HEALTHCHECK_FILE=str(path)):
                worker = JobWorker((Job.TYPE_INGEST_DOCUMENT,))
                self.assertFalse(worker.run_once())
                self.assertTrue(path.exists())
                self.assertGreater(path.stat().st_mtime, 0)
                path.unlink()
                touch_healthcheck()
                self.assertTrue(path.exists())
