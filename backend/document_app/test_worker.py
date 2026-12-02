from unittest.mock import patch

from django.core.files.storage import InMemoryStorage, Storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError

from . import tasks
from .models import RevisionWork
from .test_support import DocumentAPIFixture


class PathlessStorage(Storage):
    """A private object store with neither local paths nor direct URLs."""

    def __init__(self):
        self.backend = InMemoryStorage()

    def _open(self, name, mode="rb"):
        return self.backend.open(name, mode)

    def _save(self, name, content):
        return self.backend.save(name, content)

    def exists(self, name):
        return self.backend.exists(name)

    def delete(self, name):
        self.backend.delete(name)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "document_app.test_worker.PathlessStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class WorkerTests(DocumentAPIFixture):
    def test_offline_broker_committed_input_and_progress(self):
        with patch.object(tasks.execute, "apply_async", side_effect=OperationalError):
            response = self.client.post(
                "/api/documents/",
                {
                    "title": "Pending",
                    "file_type": "txt",
                    "file": SimpleUploadedFile("pending.txt", b"sample " * 1600),
                },
                format="multipart",
            )
        self.assertEqual(response.status_code, 201)
        self.assertIsNone(response.data["active_revision"])
        url = response.data["job_url"]
        self.assertEqual(self.client.get(url).data["attempts"], 0)
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_authenticate(self.alice)
        job = RevisionWork.objects.get(document_id=response.data["id"])
        RevisionWork.objects.filter(pk=job.pk).update(publish_after=timezone.now())
        with (
            override_settings(INGEST_BATCH_SIZE=1),
            patch.object(
                self.collection(), "upsert", wraps=self.collection().upsert
            ) as upsert,
        ):
            call_command("recover_documents")
            tasks.execute(job.pk)
            job.refresh_from_db()
            self.assertEqual(upsert.call_count, job.total_chunks)
            self.assertGreater(job.total_chunks, 1)
            self.assertTrue(
                all(len(c.kwargs["embeddings"]) == 1 for c in upsert.call_args_list)
            )
        progress = self.client.get(url).data
        self.assertEqual(
            (progress["state"], progress["completed_chunks"], progress["attempts"]),
            ("complete", job.total_chunks, 1),
        )
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertEqual(
            self.client.get(f"/api/documents/{job.document_id}/preview/").status_code,
            200,
        )

    def collection(self):
        from .vector_store import get_user_collection

        return get_user_collection(self.alice.pk)

    def test_pathless_replace_download_generate_and_cleanup(self):
        base = f"/api/documents/{self.alice_doc.pk}/"
        result = self.client.patch(
            base,
            {"file": SimpleUploadedFile("new.txt", b"Updated sample.")},
            format="multipart",
        )
        self.assertEqual(result.data["active_revision"], 2)
        self.assertEqual(
            self.client.get(base + "preview/").data["content"], "Updated sample."
        )
        for url in [
            base + "summarize/",
            base + "suggest/",
            "/api/documents/suggest-global/",
        ]:
            self.assertEqual(self.client.post(url, {}, format="json").status_code, 200)
        response = self.client.get(result.data["file"])
        self.assertEqual(b"".join(response.streaming_content), b"Updated sample.")
        self.assertEqual(self.client.delete(base).status_code, 204)
        self.assertFalse(
            RevisionWork.objects.filter(document_id=self.alice_doc.pk).exists()
        )
