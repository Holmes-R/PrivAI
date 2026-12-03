from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from feedback_app.models import ChatHistory

from . import metrics
from .models import Document, DocumentText, RevisionWork
from .test_support import DocumentAPIFixture


class LibraryPerformanceTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        metrics.reset()

    def make_document(self, title, **fields):
        values = {
            "user": self.alice,
            "title": title,
            "file_type": "txt",
            "ingestion_status": "ready",
            "revision": 1,
            "active_revision": 1,
            "chunk_count": 2,
            "created_at": timezone.now(),
        }
        values.update(fields)
        return Document.objects.create(**values)

    def test_page_is_stable_and_never_touches_chroma(self):
        created = [
            self.make_document(f"Document {index}", created_at=timezone.now())
            for index in range(12)
        ]
        with patch("document_app.views.get_user_collection") as collection:
            first = self.client.get(
                reverse("document-list-create"), {"page": 1, "page_size": 5}
            )
            second = self.client.get(
                reverse("document-list-create"), {"page": 2, "page_size": 5}
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["count"], 13)
        self.assertEqual(len(first.data["results"]), 5)
        self.assertEqual(len(second.data["results"]), 5)
        collection.assert_not_called()
        ids = [row["id"] for row in first.data["results"] + second.data["results"]]
        self.assertEqual(len(ids), len(set(ids)))
        expected = [row.pk for row in created][::-1][:10]
        self.assertEqual(ids, expected)

    def test_query_count_does_not_grow_with_page_size_or_dataset(self):
        for index in range(20):
            self.make_document(f"Document {index}")
        with CaptureQueriesContext(connection) as small_page:
            self.client.get(reverse("document-list-create"), {"page_size": 2})
        with CaptureQueriesContext(connection) as large_page:
            self.client.get(reverse("document-list-create"), {"page_size": 20})
        self.assertEqual(
            len(small_page.captured_queries), len(large_page.captured_queries)
        )

        for index in range(20, 60):
            self.make_document(f"Document {index}")
        with CaptureQueriesContext(connection) as larger_dataset:
            self.client.get(reverse("document-list-create"), {"page_size": 20})
        self.assertEqual(
            len(large_page.captured_queries), len(larger_dataset.captured_queries)
        )

    def test_list_and_detail_expose_sql_backed_states(self):
        failed = self.make_document(
            "Failed", ingestion_status="failed", active_revision=None, chunk_count=None
        )
        RevisionWork.objects.create(
            document_id=failed.pk,
            owner_id=self.alice.pk,
            revision=failed.revision,
            file_type="txt",
            state="failed",
            payload=b"retry",
        )
        processing = self.make_document(
            "Processing",
            ingestion_status="processing",
            active_revision=None,
            chunk_count=None,
        )
        RevisionWork.objects.create(
            document_id=processing.pk,
            owner_id=self.alice.pk,
            revision=processing.revision,
            file_type="txt",
            state="running",
            completed_chunks=3,
            total_chunks=9,
        )
        empty = self.make_document("Empty", chunk_count=0)

        response = self.client.get(
            reverse("document-list-create"), {"page_size": 50}
        )
        rows = {row["id"]: row for row in response.data["results"]}
        self.assertEqual(rows[failed.pk]["state"], "failed")
        self.assertTrue(rows[failed.pk]["retryable"])
        self.assertEqual(rows[failed.pk]["job_state"], "failed")
        self.assertEqual(rows[processing.pk]["state"], "processing")
        self.assertFalse(rows[processing.pk]["retryable"])
        self.assertEqual(rows[processing.pk]["job_completed_chunks"], 3)
        self.assertEqual(rows[processing.pk]["job_total_chunks"], 9)
        self.assertEqual(rows[empty.pk]["state"], "empty")

        detail = self.client.get(reverse("document-detail", args=[processing.pk]))
        self.assertEqual(detail.data["state"], "processing")
        self.assertEqual(detail.data["job_total_chunks"], 9)

    def test_failed_job_without_payload_is_not_retryable(self):
        failed = self.make_document(
            "Unretryable",
            ingestion_status="failed",
            active_revision=None,
            chunk_count=None,
        )
        RevisionWork.objects.create(
            document_id=failed.pk,
            owner_id=self.alice.pk,
            revision=failed.revision,
            file_type="txt",
            state="failed",
            payload=None,
        )
        response = self.client.get(reverse("document-detail", args=[failed.pk]))
        self.assertEqual(response.data["state"], "failed")
        self.assertFalse(response.data["retryable"])

    def test_preview_reuses_revision_text(self):
        DocumentText.objects.filter(document=self.alice_doc).delete()
        with patch(
            "document_app.text_cache.extract_text_from_file",
            return_value="Amber sample.",
        ) as extract:
            first = self.client.get(
                reverse("document-preview", args=[self.alice_doc.pk])
            )
            second = self.client.get(
                reverse("document-preview", args=[self.alice_doc.pk])
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data["content"], "Amber sample.")
        self.assertEqual(second.data["content"], "Amber sample.")
        self.assertEqual(extract.call_count, 1)
        self.assertTrue(
            DocumentText.objects.filter(
                document=self.alice_doc, revision=self.alice_doc.active_revision
            ).exists()
        )

    def test_preview_uses_new_revision_text_after_replacement(self):
        old_text = DocumentText.objects.get(
            document=self.alice_doc, revision=self.alice_doc.active_revision
        ).text
        response = self.client.patch(
            f"/api/documents/{self.alice_doc.pk}/",
            {
                "file": SimpleUploadedFile(
                    "updated.txt", b"Updated amber sample with more detail."
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        preview = self.client.get(
            reverse("document-preview", args=[self.alice_doc.pk])
        )
        self.assertEqual(preview.status_code, 200)
        self.assertIn("Updated amber sample", preview.data["content"])
        self.assertNotEqual(preview.data["content"], old_text)
        self.assertTrue(
            DocumentText.objects.filter(
                document=self.alice_doc, revision=response.data["active_revision"]
            ).exists()
        )


class HistoryPaginationTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        cache.clear()

    def test_history_pages_are_stable_and_complete(self):
        rows = [
            ChatHistory.objects.create(
                user=self.alice,
                document=self.alice_doc,
                question=f"Question {index}",
                answer="Synthetic answer.",
            )
            for index in range(25)
        ]
        expected = [
            row.pk
            for row in ChatHistory.objects.filter(user=self.alice).order_by(
                "-created_at", "-pk"
            )
        ]
        collected = []
        url = reverse("chat-history")
        params = {"document_id": self.alice_doc.pk, "page_size": 10}
        while url:
            response = self.client.get(url, params)
            self.assertEqual(response.status_code, 200)
            collected.extend(row["id"] for row in response.data["results"])
            url = response.data["next"]
            params = None
        self.assertEqual(collected, expected)
        self.assertEqual(len(collected), len(rows))
        self.assertEqual(len(collected), len(set(collected)))


class GenerationCacheTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.summary_url = f"/api/documents/{self.alice_doc.pk}/summarize/"

    def test_summary_is_cached_per_revision_and_user(self):
        first = self.client.post(self.summary_url, {}, format="json")
        second = self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.data["summary"], first.data["summary"])
        self.assertEqual(self.fake_llm.call_count, 1)

        response = self.client.patch(
            f"/api/documents/{self.alice_doc.pk}/",
            {
                "file": SimpleUploadedFile(
                    "updated.txt", b"Updated amber sample with more detail."
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["active_revision"], 2)
        # A changed revision must not reuse the old summary.
        self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(self.fake_llm.call_count, 2)

    def test_provider_and_privacy_changes_use_a_different_key(self):
        self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(self.fake_llm.call_count, 1)
        with (
            override_settings(
                ALLOW_CLOUD_GENERATION=True,
                GEMINI_MODEL="synthetic-model",
                GEMINI_API_KEY="mock",
            ),
            patch(
                "document_app.generation.cloud_generate",
                return_value="Cloud summary.",
            ) as cloud,
        ):
            cloud_first = self.client.post(
                self.summary_url, {"mode": "cloud"}, format="json"
            )
            cloud_second = self.client.post(
                self.summary_url, {"mode": "cloud"}, format="json"
            )
        self.assertEqual(cloud_first.status_code, 200)
        self.assertEqual(cloud_first.data["summary"], "Cloud summary.")
        self.assertEqual(cloud_second.data["summary"], "Cloud summary.")
        self.assertEqual(cloud.call_count, 1)
        self.assertEqual(self.fake_llm.call_count, 1)

    def test_cached_result_is_not_returned_after_visibility_changes(self):
        self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(self.fake_llm.call_count, 1)
        Document.objects.filter(pk=self.alice_doc.pk).update(workspace=self.bob_doc.workspace)
        denied = self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(denied.status_code, 404)
        self.client.force_authenticate(self.bob)
        allowed = self.client.post(self.summary_url, {}, format="json")
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(self.fake_llm.call_count, 2)


class MetricsTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        cache.clear()
        metrics.reset()

    def test_metrics_have_safe_labels_and_queue_gauges(self):
        self.client.get(reverse("document-list-create"))
        self.client.post(
            f"/api/documents/{self.alice_doc.pk}/summarize/", {}, format="json"
        )
        failed = Document.objects.create(
            user=self.alice,
            title="Metric failed",
            file_type="txt",
            revision=1,
            active_revision=None,
            ingestion_status="failed",
        )
        RevisionWork.objects.create(
            document_id=failed.pk,
            owner_id=self.alice.pk,
            revision=1,
            file_type="txt",
            state="failed",
            payload=b"retry",
        )
        queued = Document.objects.create(
            user=self.alice,
            title="Metric queued",
            file_type="txt",
            revision=1,
            active_revision=None,
            ingestion_status="processing",
        )
        RevisionWork.objects.create(
            document_id=queued.pk,
            owner_id=self.alice.pk,
            revision=1,
            file_type="txt",
            state="queued",
            created_at=timezone.now() - timedelta(minutes=5),
        )

        snapshot = metrics.snapshot()
        self.assertTrue(
            any(
                row["name"] == "api_requests_total"
                and row["labels"].get("view") == "document-list-create"
                for row in snapshot["counters"]
            )
        )
        self.assertTrue(
            any(
                row["name"] == "provider_latency_seconds"
                and row["labels"].get("action") == "summary"
                for row in snapshot["latencies"]
            )
        )
        self.assertGreaterEqual(snapshot["gauges"]["failed_indexing_jobs"], 1)
        self.assertGreaterEqual(snapshot["gauges"]["oldest_queued_seconds"], 300)
        label_values = [
            value
            for row in snapshot["counters"] + snapshot["latencies"]
            for value in row["labels"].values()
        ]
        for value in label_values:
            self.assertNotIn("Amber sample.", value)
            self.assertNotEqual(value, str(self.alice.pk))
