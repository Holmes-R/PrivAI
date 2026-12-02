from unittest.mock import patch

from django.test import override_settings, tag
from django.urls import reverse

from . import vector_store
from .test_support import DocumentAPIFixture


@tag("integration")
class ChromaIsolationTests(DocumentAPIFixture):
    def configure_storage(self, root):
        self.enterContext(override_settings(BASE_DIR=root))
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
            self.assertEqual(
                [row["sources"] for row in history.data], [answer.data["sources"]]
            )
            self.assertNotContains(history, other)
