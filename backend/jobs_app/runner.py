"""Worker loop and job dispatch."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from django.conf import settings

from . import queue
from .models import Job

logger = logging.getLogger(__name__)


def touch_healthcheck():
    """Record a liveness timestamp for container/process health checks.

    The path is intentionally best-effort: a read-only or missing /tmp must not
    stop a worker from processing jobs.
    """
    path = getattr(settings, 'JOB_HEALTHCHECK_FILE', '') or ''
    if not path:
        return
    try:
        target = Path(path)
        temporary = target.with_name(f'.{target.name}.{os.getpid()}.tmp')
        temporary.write_text(str(time.time()))
        os.replace(temporary, target)
    except OSError:
        pass


QUEUE_GROUPS = {
    'ingestion': Job.INGESTION_TYPES + Job.EMBEDDING_TYPES,
    'embeddings': Job.EMBEDDING_TYPES,
    'cleanup': Job.CLEANUP_TYPES,
    'maintenance': Job.MAINTENANCE_TYPES,
    'all': tuple(value for value, _ in Job.TYPE_CHOICES),
}


def parse_queues(value):
    groups = []
    for name in (value or 'ingestion').split(','):
        name = name.strip()
        if not name:
            continue
        if name not in QUEUE_GROUPS:
            raise ValueError(f'Unknown queue group: {name}')
        groups.extend(QUEUE_GROUPS[name])
    seen = []
    for item in groups:
        if item not in seen:
            seen.append(item)
    if not seen:
        raise ValueError('At least one queue group is required.')
    return tuple(seen)


class JobWorker:
    def __init__(self, job_types=None):
        self.job_types = tuple(job_types or QUEUE_GROUPS['ingestion'])
        self.job = None

    def heartbeat(self, progress=None, message=None):
        touch_healthcheck()
        if self.job is None:
            return False
        return queue.heartbeat(
            self.job, progress=progress, message=message
        )

    def _handle(self, job):
        # Imported lazily so jobs_app has no import-time dependency on the
        # knowledge domain.
        from knowledge_app.ingestion.handlers import handle

        return handle(job, self)

    def run_once(self):
        touch_healthcheck()
        job = queue.claim(self.job_types)
        if job is None:
            return False
        self.job = job
        if not queue.mark_running(job):
            # The lease was recovered by another process before we started.
            self.job = None
            return True
        logger.info('job_started id=%s type=%s', job.id, job.job_type)
        try:
            result = self._handle(job)
        except Exception as error:
            queue.fail(job, error)
            logger.warning(
                'job_failed id=%s type=%s error=%s',
                job.id,
                job.job_type,
                type(error).__name__,
            )
        else:
            queue.succeed(job, result=result or {}, message='Completed.')
            logger.info('job_succeeded id=%s type=%s', job.id, job.job_type)
        finally:
            self.job = None
        return True

    def run(self, max_jobs=None):
        processed = 0
        while max_jobs is None or processed < max_jobs:
            if not self.run_once():
                break
            processed += 1
        return processed

    def run_forever(self, stop_event=None):
        poll = max(0.5, settings.JOB_POLL_INTERVAL_SECONDS)
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            touch_healthcheck()
            queue.recover_expired()
            worked = self.run_once()
            if not worked:
                if stop_event is not None:
                    stop_event.wait(poll)
                else:
                    time.sleep(poll)
