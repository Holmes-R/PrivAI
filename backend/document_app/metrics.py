"""Metrics with deliberately small, non-identifying labels.

Request/provider counters and latency summaries are process-local and are also
written as structured log lines. The SQL-derived queue and failure gauges can
be read from any process. ``document_metrics`` prints a snapshot for the
process that runs it, plus the SQL gauges.

Labels never include document text, titles, questions, or user identifiers.
"""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from threading import Lock

from django.utils import timezone

logger = logging.getLogger("privai.metrics")

_lock = Lock()
_counters = Counter()
_latencies = defaultdict(lambda: [0, 0.0, 0.0])  # count, sum, max


def reset():
    with _lock:
        _counters.clear()
        _latencies.clear()


def _labels(items):
    return tuple(sorted((key, str(value)) for key, value in items.items()))


def _increment(name, labels):
    with _lock:
        _counters[(name, _labels(labels))] += 1


def _observe(name, labels, seconds):
    key = (name, _labels(labels))
    with _lock:
        row = _latencies[key]
        row[0] += 1
        row[1] += seconds
        row[2] = max(row[2], seconds)


def observe_api(view, method, status, seconds):
    labels = {"view": view or "unmatched", "method": method, "status": status}
    _increment("api_requests_total", labels)
    _observe("api_latency_seconds", labels, seconds)
    logger.info(
        "metric api_latency_seconds view=%s method=%s status=%s value=%.6f",
        labels["view"],
        method,
        status,
        seconds,
    )


def observe_provider(mode, action, outcome, seconds):
    labels = {"mode": mode, "action": action, "outcome": outcome}
    _observe("provider_latency_seconds", labels, seconds)
    _increment("provider_requests_total", labels)
    logger.info(
        "metric provider_latency_seconds mode=%s action=%s outcome=%s value=%.6f",
        mode,
        action,
        outcome,
        seconds,
    )


def record_generation(action, mode, outcome):
    labels = {"action": action, "mode": mode, "outcome": outcome}
    _increment("generation_requests_total", labels)
    logger.info(
        "metric generation_requests_total action=%s mode=%s outcome=%s",
        action,
        mode,
        outcome,
    )


def oldest_queued_seconds(now=None):
    from .models import RevisionWork

    now = now or timezone.now()
    oldest = (
        RevisionWork.objects.filter(cleanup=False, state="queued")
        .order_by("created_at")
        .values_list("created_at", flat=True)
        .first()
    )
    return max(0.0, (now - oldest).total_seconds()) if oldest else 0.0


def failed_indexing_jobs():
    from .models import RevisionWork

    return RevisionWork.objects.filter(cleanup=False, state="failed").count()


def snapshot():
    with _lock:
        counters = [
            {"name": name, "labels": dict(labels), "value": value}
            for (name, labels), value in sorted(_counters.items())
        ]
        latencies = [
            {
                "name": name,
                "labels": dict(labels),
                "count": row[0],
                "sum_seconds": row[1],
                "max_seconds": row[2],
            }
            for (name, labels), row in sorted(_latencies.items())
        ]
    gauges = {}
    try:
        gauges["oldest_queued_seconds"] = oldest_queued_seconds()
        gauges["failed_indexing_jobs"] = failed_indexing_jobs()
    except Exception:
        logger.exception("metric gauge collection failed")
    return {"counters": counters, "latencies": latencies, "gauges": gauges}
