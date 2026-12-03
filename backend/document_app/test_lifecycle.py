import hashlib
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import close_old_connections, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from docx import Document as WordDocument

from . import lifecycle
from .models import Document, RevisionWork
from .tasks import execute
from .test_support import DocumentAPIFixture, FakeEmbeddingModel


class LifecycleTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        self.url = f"/api/documents/{self.alice_doc.pk}/"
        self.jobs = RevisionWork.objects.filter(document_id=self.alice_doc.pk)
        self.collection = lifecycle.get_user_collection(self.alice.pk)

    def replace(self, data=b"Updated sample.", **fields):
        return self.client.patch(
            self.url,
            {"file": SimpleUploadedFile("sample.txt", data), **fields},
            format="multipart",
        )

    def test_initial_and_file_only_replacement(self):
        self.assertEqual(
            self.alice_doc.content_hash, hashlib.sha256(b"Amber sample.").hexdigest()
        )
        self.assertEqual(self.alice_doc.active_revision, 1)
        old = self.alice_doc.file.name
        response = self.replace()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["revision"], 2)
        self.assertEqual(response.data["active_revision"], 2)
        self.assertEqual(response.data["chunk_count"], 1)
        self.assertFalse(self.alice_doc.file.storage.exists(old))
        self.assertEqual(
            self.client.get(self.url + "preview/").data["content"], "Updated sample."
        )
        self.assertEqual(
            self.client.get(self.url + "preview/?revision=1").status_code, 404
        )
        calls = self.collection.upsert.call_count
        self.assertEqual(self.replace().data["revision"], 2)
        execute(self.jobs.get().pk)
        self.assertEqual(self.collection.upsert.call_count, calls)

    def test_invalid_uploads_do_not_consume_revision(self):
        for data, fields in [
            (b" \n ", {}),
            (b"%PDF-broken", {"file_type": "pdf"}),
            (b"PK\x03\x04 broken", {"file_type": "docx"}),
            (b"plain\x00binary", {}),
            (b"%PDF-file", {}),
        ]:
            with self.subTest(fields=fields):
                self.assertEqual(self.replace(data, **fields).status_code, 400)
        with override_settings(DOCUMENT_MAX_BYTES=4):
            self.assertEqual(self.replace().status_code, 400)
        self.alice_doc.refresh_from_db()
        self.assertEqual(self.alice_doc.revision, 1)

    def test_pdf_and_docx_limits(self):
        output = BytesIO()
        word = WordDocument()
        word.add_paragraph("Synthetic sample.")
        word.save(output)
        with override_settings(DOCUMENT_MAX_DOCX_BYTES=32):
            self.assertEqual(
                self.replace(output.getvalue(), file_type="docx").status_code, 400
            )
        self.assertEqual(
            self.replace(output.getvalue(), file_type="docx").status_code, 200
        )
        from PIL import Image

        pdf = BytesIO()
        Image.new("RGB", (10, 10)).save(
            pdf, "PDF", save_all=True, append_images=[Image.new("RGB", (10, 10))]
        )
        with override_settings(DOCUMENT_MAX_PDF_PAGES=1):
            self.assertIn(
                "page limit", str(self.replace(pdf.getvalue(), file_type="pdf").data)
            )
        self.assertEqual(self.client.post(self.url + "jobs/3/").status_code, 202)
        self.assertIn("no extractable text", self.client.get(self.url).data["failure_reason"])

    def test_failed_replacement_and_cleanup_retry(self):
        with patch.object(
            self.collection, "upsert", side_effect=RuntimeError("internal diagnostic")
        ):
            result = self.replace()
            for _ in range(2):
                self.jobs.update(publish_after=timezone.now())
                call_command("recover_documents")
            result = self.client.get(self.url)
        self.assertEqual(result.data["ingestion_status"], "failed")
        self.assertNotIn("diagnostic", str(result.data))
        self.assertEqual(result.data["active_revision"], 1)
        self.assertEqual(
            self.client.get(self.url + "preview/").data["content"], "Amber sample."
        )
        self.assertEqual(self.client.post(self.url + "jobs/2/").status_code, 202)
        self.alice_doc.refresh_from_db()
        self.assertEqual(self.alice_doc.active_revision, 2)
        file_url = self.alice_doc.file.url
        with patch.object(self.collection, "delete", side_effect=OSError):
            self.assertEqual(self.client.delete(self.url).status_code, 204)
        job = self.jobs.get()
        self.assertEqual(
            (job.owner_id, job.revision, job.cleanup), (self.alice.pk, 2, True)
        )
        self.assertTrue(job.filename)
        for path in (file_url, self.url + "preview/"):
            self.assertEqual(self.client.get(path).status_code, 404)
        result = self.client.post(
            "/api/documents/search/", {"query": "sample"}, format="json"
        )
        self.assertEqual(result.data["results"], [])
        self.assertEqual(
            self.client.post(
                "/api/documents/ask/",
                {"question": "Sample?", "document_id": job.document_id},
                format="json",
            ).status_code,
            404,
        )
        RevisionWork.objects.update(publish_after=timezone.now())
        call_command("recover_documents")
        call_command("recover_documents")
        self.assertFalse(self.jobs.exists())

    def test_admin_and_user_cascade_queue_cleanup(self):
        with patch.object(self.collection, "delete", side_effect=OSError):
            admin.site._registry[Document].delete_queryset(
                None, Document.objects.filter(pk=self.alice_doc.pk)
            )
            owner_id = self.bob.pk
            self.bob.delete()
        self.assertTrue(
            RevisionWork.objects.filter(cleanup=True, owner_id=owner_id).exists()
        )
        self.assertTrue(self.jobs.get().cleanup)
        RevisionWork.objects.update(publish_after=timezone.now())
        call_command("recover_documents")
        self.assertFalse(RevisionWork.objects.exists())

    def overlap(self, delete):
        with patch.object(execute, "apply_async"):
            queued = self.replace()
        self.assertEqual(queued.data["ingestion_status"], "processing")
        self.assertEqual(queued.data["active_revision"], 1)
        stale = self.jobs.get(revision=2)
        entered, release = Event(), Event()

        class SlowModel(FakeEmbeddingModel):
            def encode(self, texts, **kwargs):
                if "Updated sample." in texts[0]:
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError
                return super().encode(texts, **kwargs)

        def index():
            close_old_connections()
            try:
                execute(stale.pk)
            finally:
                connections.close_all()

        with (
            patch.object(lifecycle, "get_embedding_model", return_value=SlowModel()),
            ThreadPoolExecutor(1) as pool,
        ):
            running = pool.submit(index)
            try:
                self.assertTrue(entered.wait(5))
                if delete:
                    self.assertEqual(self.client.delete(self.url).status_code, 204)
                else:
                    self.assertEqual(
                        self.replace(b"Newest sample.").data["active_revision"], 3
                    )
            finally:
                release.set()
            running.result(timeout=5)
        execute(stale.pk)
        self.assertFalse(self.jobs.filter(revision=2).exists())
        if delete:
            self.assertFalse(Document.objects.filter(pk=stale.document_id).exists())
        else:
            self.alice_doc.refresh_from_db()
            self.assertEqual(self.alice_doc.active_revision, 3)
            self.assertEqual(
                self.client.get(self.url + "preview/").data["content"], "Newest sample."
            )

    def test_overlapping_revisions(self):
        self.overlap(delete=False)

    def test_delete_during_embedding(self):
        self.overlap(delete=True)


class LegacyMigrationTests(TransactionTestCase):
    def test_existing_file_and_unversioned_chunks(self):
        previous = ("document_app", "0001_initial")
        latest = ("document_app", "0008_sharepointitem_document_sharepoint_item_and_more")
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        executor.migrate([previous])
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(leaves))
        apps = executor.loader.project_state([previous]).apps
        user = get_user_model().objects.create(email="legacy@example.test")
        filename = "documents/legacy.txt"
        old = apps.get_model("document_app", "Document").objects.create(
            user_id=user.pk, file=filename, file_type="txt", title="Legacy inventory"
        )
        other = get_user_model().objects.create(email="other-legacy@example.test")
        other_doc = apps.get_model("document_app", "Document").objects.create(
            user_id=other.pk, title="Legacy inventory", file_type="txt")
        from feedback_app.models import ChatHistory
        history = ChatHistory.objects.create(document_id=old.pk, user_id=user.pk, question="Sample?", answer="Sample.")
        MigrationExecutor(connection).migrate([latest])
        self.assertEqual(ChatHistory.objects.get(pk=history.pk).user_id, user.pk)
        from document_app.access import accessible_documents
        self.assertEqual(list(accessible_documents(other).values_list("pk", flat=True)), [other_doc.pk])
        self.assertEqual(list(accessible_documents(user).values_list("pk", flat=True)), [old.pk])
        doc = Document.objects.get(pk=old.pk)
        self.assertTrue(doc.workspace.is_personal)
        self.assertEqual(list(doc.workspace.memberships.values_list("user_id", "role")), [(user.pk, "owner")])
        self.assertEqual(
            (doc.revision, doc.active_revision, doc.file.name), (0, 0, filename)
        )
        self.assertEqual(
            RevisionWork.objects.get(document_id=doc.pk).filename, filename
        )
        from tempfile import TemporaryDirectory

        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(get_user_model().objects.get(pk=user.pk))
        with (
            TemporaryDirectory() as root,
            override_settings(MEDIA_ROOT=root),
            patch("document_app.vector_store._client") as chroma,
            patch("document_app.vector_store._model", FakeEmbeddingModel()),
        ):
            path = Path(root, filename)
            path.parent.mkdir()
            path.write_bytes(b"Legacy sample.")
            collection = chroma.get_or_create_collection.return_value
            collection.get.return_value = {"ids": [f"doc{doc.pk}_c0"]}
            collection.query.return_value = {
                "documents": [["Legacy sample.", "Unpublished", "Foreign"]],
                "metadatas": [
                    [
                        {"document_id": doc.pk},
                        {"doc_id": doc.pk, "revision": 2},
                        {"document_id": doc.pk + 10},
                    ]
                ],
                "distances": [[0, 0, 0]],
            }
            result = client.post("/api/documents/search/", {"query": "sample"}).data[
                "results"
            ]
            self.assertEqual([s["text"] for s in result], ["Legacy sample."])
            call_command("recover_documents", inventory=True)
            doc.refresh_from_db()
            self.assertEqual(doc.chunk_count, 1)
            self.assertEqual(
                doc.content_hash, hashlib.sha256(path.read_bytes()).hexdigest()
            )
