from django.urls import reverse
from feedback_app.models import ChatHistory

from .test_support import DocumentAPIFixture


class DocumentIsolationTests(DocumentAPIFixture):
    def test_list_detail_and_preview(self):
        listing = self.client.get(reverse("document-list-create"))
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(
            [row["id"] for row in listing.data["results"]], [self.alice_doc.pk]
        )
        detail = self.client.get(reverse("document-detail", args=[self.alice_doc.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["id"], self.alice_doc.pk)
        preview = self.client.get(reverse("document-preview", args=[self.alice_doc.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data["content"], "Amber sample.")
        for route in ("document-detail", "document-preview"):
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=[self.bob_doc.pk]))
                self.assertEqual(response.status_code, 404)
                self.assertNotContains(response, "Violet sample.", status_code=404)
                self.assertNotContains(response, self.title, status_code=404)

    def test_file_url_is_an_owner_only_attachment(self):
        response = self.client.get(self.alice_doc.file.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/octet-stream")
        self.assertTrue(response["Content-Disposition"].startswith("attachment;"))
        self.assertEqual(b"".join(response.streaming_content), b"Amber sample.")
        self.assertEqual(self.client.get(self.bob_doc.file.url).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.alice_doc.file.url).status_code, 401)

    def test_only_owner_can_delete(self):
        foreign = reverse("document-detail", args=[self.bob_doc.pk])
        self.assertEqual(self.client.delete(foreign).status_code, 404)
        own = reverse("document-detail", args=[self.alice_doc.pk])
        self.assertEqual(self.client.delete(own).status_code, 204)
        self.assertFalse(self.alice_doc.file.storage.exists(self.alice_doc.file.name))
        self.assertEqual(self.client.get(own).status_code, 404)
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get(foreign).status_code, 200)
        preview = self.client.get(reverse("document-preview", args=[self.bob_doc.pk]))
        self.assertEqual(preview.data["content"], "Violet sample.")

    def test_history_filters_by_owner_and_document(self):
        for doc, color in [(self.alice_doc, "Amber"), (self.bob_doc, "Violet")]:
            ChatHistory.objects.create(
                user=doc.user,
                document=doc,
                question=color,
                answer=color,
                sources=[{"text": color}],
            )
        url = reverse("chat-history")
        for params in ({}, {"document_id": self.alice_doc.pk}):
            response = self.client.get(url, params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                [row["document"] for row in response.data["results"]],
                [self.alice_doc.pk],
            )
            self.assertNotContains(response, "Violet")
        foreign = self.client.get(url, {"document_id": self.bob_doc.pk})
        self.assertEqual(foreign.status_code, 200)
        self.assertEqual(foreign.data["results"], [])
