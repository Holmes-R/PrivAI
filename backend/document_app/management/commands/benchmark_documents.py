"""Synthetic before/after benchmark for library, history, and summary paths.

The command only creates synthetic documents and chat rows, uses a temporary
media root, and removes its user at the end. It works against both the current
tree and the pre-pagination baseline by detecting the list response shape.
"""

import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter, sleep
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.test import override_settings
from django.urls import reverse
from feedback_app.models import ChatHistory
from rest_framework.test import APIClient

from document_app.models import Document


def percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))
    return ordered[index]


def page_rows(payload):
    if isinstance(payload, dict):
        if "results" in payload:
            return payload["results"]
        return [payload] if payload else []
    return payload or []


class CountingCollection:
    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return MagicMock()


class Command(BaseCommand):
    help = "Measure a synthetic library/history/summary workload before or after."

    def add_arguments(self, parser):
        parser.add_argument("--documents", type=int, default=120)
        parser.add_argument("--history", type=int, default=240)
        parser.add_argument("--concurrency", type=int, default=8)
        parser.add_argument("--requests", type=int, default=40)
        parser.add_argument("--page-size", type=int, default=20)
        parser.add_argument(
            "--provider-delay-ms",
            type=float,
            default=0.0,
            help="Synthetic latency added to each provider call.",
        )
        parser.add_argument("--output", default="")

    def handle(self, *args, **options):
        user_model = get_user_model()
        user = user_model.objects.create(email="benchmark@example.test")
        documents = options["documents"]
        history_rows = options["history"]
        concurrency = options["concurrency"]
        request_count = options["requests"]
        page_size = options["page_size"]
        provider_delay = options["provider_delay_ms"] / 1000.0

        with tempfile.TemporaryDirectory() as media_root, override_settings(
            MEDIA_ROOT=media_root,
            ALLOWED_HOSTS=["testserver", "localhost"],
            SECURE_SSL_REDIRECT=False,
        ):
            try:
                result = self.run_benchmark(
                    user,
                    documents=documents,
                    history_rows=history_rows,
                    concurrency=concurrency,
                    request_count=request_count,
                    page_size=page_size,
                    provider_delay=provider_delay,
                )
            finally:
                Document.objects.filter(user=user).delete()
                user.delete()
        result["dataset"] = {
            "documents": documents,
            "history_rows": history_rows,
            "concurrency": concurrency,
            "requests_per_scenario": request_count,
            "page_size": page_size,
            "synthetic_provider_delay_ms": options["provider_delay_ms"],
        }
        rendered = json.dumps(result, indent=2, sort_keys=True)
        self.stdout.write(rendered)
        if options["output"]:
            with open(options["output"], "w", encoding="utf-8") as stream:
                stream.write(rendered + "\n")

    def run_benchmark(
        self,
        user,
        *,
        documents,
        history_rows,
        concurrency,
        request_count,
        page_size,
        provider_delay,
    ):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        document_ids = []
        for index in range(documents):
            text = (f"Synthetic document {index}. " * 200).strip()
            doc = Document(
                user=user,
                title=f"Synthetic document {index}",
                file_type="txt",
                revision=1,
                active_revision=1,
                ingestion_status="ready",
                chunk_count=5,
            )
            doc.file.save(f"benchmark/{index}.txt", ContentFile(text.encode()), save=False)
            doc.save()
            document_ids.append(doc.pk)

        target = document_ids[0]
        ChatHistory.objects.bulk_create(
            [
                ChatHistory(
                    user=user,
                    document_id=target,
                    question=f"Synthetic question {index}",
                    answer="Synthetic answer.",
                    sources=[],
                )
                for index in range(history_rows)
            ]
        )

        api = APIClient()
        api.force_authenticate(user)
        chroma = CountingCollection()
        def provider_call(*args, **kwargs):
            if provider_delay:
                sleep(provider_delay)
            return "Synthetic benchmark answer."

        provider = MagicMock(side_effect=provider_call)
        extraction = MagicMock(return_value="Synthetic document text.")
        patches = [
            patch("document_app.views.get_user_collection", chroma),
            patch("document_app.retrieval.get_user_collection", chroma),
            patch("document_app.generation.local_generate", provider),
        ]
        for module_name in (
            "document_app.views",
            "document_app.rag",
            "document_app.text_cache",
        ):
            try:
                module = __import__(module_name, fromlist=["extract_text_from_file"])
            except ImportError:
                continue
            if hasattr(module, "extract_text_from_file"):
                patches.append(
                    patch(f"{module_name}.extract_text_from_file", extraction)
                )
        for patcher in patches:
            patcher.start()
        try:
            scenarios = {
                "library_page": self.measure(
                    api,
                    user,
                    f"{reverse('document-list-create')}?page=1&page_size={page_size}",
                    concurrency=concurrency,
                    request_count=request_count,
                    chroma=chroma,
                    provider=provider,
                    extraction=extraction,
                ),
                "document_detail": self.measure(
                    api,
                    user,
                    reverse("document-detail", args=[target]),
                    concurrency=concurrency,
                    request_count=request_count,
                    chroma=chroma,
                    provider=provider,
                    extraction=extraction,
                ),
                "history_page": self.measure(
                    api,
                    user,
                    f"{reverse('chat-history')}?document_id={target}"
                    f"&page=1&page_size={page_size}",
                    concurrency=concurrency,
                    request_count=request_count,
                    chroma=chroma,
                    provider=provider,
                    extraction=extraction,
                ),
            }
            summary_url = reverse("document-summarize", args=[target])
            summary_client = APIClient()
            summary_client.force_authenticate(user)
            summary_client.post(summary_url, {}, format="json")
            provider.reset_mock()
            extraction.reset_mock()
            chroma.calls = 0
            with CaptureQueriesContext(connection) as queries:
                summary_client.post(summary_url, {}, format="json")
            summary_sql_queries = len(queries.captured_queries)
            summary_timings = self.timed_requests(
                summary_client,
                user,
                summary_url,
                method="POST",
                concurrency=concurrency,
                request_count=request_count,
                warmup=False,
            )
            scenarios["summary_repeat"] = {
                "requests": request_count + 1,
                "rows_returned": 1,
                "p95_ms": round(percentile(summary_timings, 0.95) * 1000, 2),
                "sql_queries": summary_sql_queries,
                "chroma_calls": chroma.calls,
                "provider_calls": provider.call_count,
                "text_extractions": extraction.call_count,
            }
        finally:
            for patcher in patches:
                patcher.stop()
        return {"scenarios": scenarios}

    def measure(
        self,
        api,
        user,
        url,
        *,
        concurrency,
        request_count,
        chroma,
        provider,
        extraction,
        method="GET",
    ):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        chroma.calls = 0
        provider.reset_mock()
        extraction.reset_mock()
        with CaptureQueriesContext(connection) as queries:
            response = api.get(url) if method == "GET" else api.post(url, {}, format="json")
        sql_queries = len(queries.captured_queries)
        rows = page_rows(response.data)
        timings = self.timed_requests(
            api,
            user,
            url,
            method=method,
            concurrency=concurrency,
            request_count=request_count,
        )
        return {
            "requests": request_count,
            "rows_returned": len(rows),
            "p95_ms": round(percentile(timings, 0.95) * 1000, 2),
            "sql_queries": sql_queries,
            "chroma_calls": chroma.calls,
            "provider_calls": provider.call_count,
            "text_extractions": extraction.call_count,
        }

    def timed_requests(
        self, api, user, url, *, method, concurrency, request_count, warmup=True
    ):
        def call():
            close_old_connections()
            client = APIClient()
            client.force_authenticate(user)
            started = perf_counter()
            if method == "GET":
                client.get(url)
            else:
                client.post(url, {}, format="json")
            elapsed = perf_counter() - started
            close_old_connections()
            return elapsed

        # Warm caches and connections so the measured run is steady-state.
        if warmup:
            call()
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            return list(pool.map(lambda _: call(), range(request_count)))
