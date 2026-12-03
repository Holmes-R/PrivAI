from unittest.mock import patch

from django.test import override_settings, tag
from django.urls import reverse

from . import vector_store
from .models import Document, RevisionWork
from .test_support import DocumentAPIFixture


@tag("integration")
class ChromaIsolationTests(DocumentAPIFixture):
    def configure_storage(self, root):
        self.enterContext(override_settings(BASE_DIR=root, CHROMA_HOST=""))
        self.enterContext(patch.object(vector_store, "_client", None))
        self.addCleanup(vector_store._get_client().close)

    def test_retrieval_and_history_use_the_owners_index(self):
        for owner, doc, other in [
            (self.alice, self.alice_doc, "Violet"),
            (self.bob, self.bob_doc, "Amber"),
        ]:
            self.client.force_authenticate(owner)
            search = self.client.post(
                reverse("search"), {"query": "inventory"}, format="json"
            )
            self.assertEqual(search.status_code, 200)
            self.assertEqual(
                [hit["document_id"] for hit in search.data["results"]], [doc.pk]
            )
            self.assertNotContains(search, other)

            answer = self.client.post(
                "/api/documents/ask/",
                {
                    "question": "Which sample?",
                    "document_id": doc.pk,
                },
                format="json",
            )
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer.data["answer"], self.fake_llm.return_value)
            self.assertEqual(
                [s["document_id"] for s in answer.data["sources"]], [doc.pk]
            )
            self.assertNotContains(answer, other)
            history = self.client.get(reverse("chat-history"))
            self.assertEqual(history.status_code, 200)
            stored = history.data["results"][0]["sources"]
            self.assertEqual(
                [(s["document_id"], s["chunk_id"]) for s in stored],
                [(s["document_id"], s["chunk_id"]) for s in answer.data["sources"]],
            )
            self.assertTrue(all(s["status"] == "available" for s in stored))
            self.assertNotContains(history, other)

        # Mixed collection during upgrade, including a physical obsolete vector.
        self.client.force_authenticate(self.alice)
        legacy = Document.objects.create(
            user=self.alice,
            title=self.title,
            file_type="txt",
            revision=0,
            active_revision=0,
            ingestion_status="legacy",
        )
        RevisionWork.objects.create(
            document_id=legacy.pk, owner_id=self.alice.pk, revision=0, file_type="txt"
        )
        collection = vector_store.get_user_collection(self.alice.pk)
        collection.add(
            ids=[f"doc{legacy.pk}_c0", "obsolete"],
            embeddings=[[1.0, 0.0], [1.0, 0.0]],
            documents=["Legacy sample.", "Obsolete sample."],
            metadatas=[
                {"document_id": legacy.pk, "title": self.title},
                {
                    "doc_id": self.alice_doc.pk,
                    "revision": 17,
                    "revision_key": "obsolete",
                },
            ],
        )
        result = self.client.post(reverse("search"), {"query": "sample"}, format="json")
        self.assertEqual(
            {(hit["document_id"], hit["revision"]) for hit in result.data["results"]},
            {(self.alice_doc.pk, 1), (legacy.pk, 0)},
        )
        self.assertNotContains(result, "Obsolete")
