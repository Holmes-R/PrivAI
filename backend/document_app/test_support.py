from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import numpy as np
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITransactionTestCase

from . import vector_store
from .models import Document


class FakeEmbeddingModel:
    def encode(self, texts, normalize_embeddings=False):
        return np.tile([1.0, 0.0], (len(texts), 1))


class DocumentAPIFixture(APITransactionTestCase):
    title = "Sample inventory"

    def setUp(self):
        super().setUp()
        root = Path(self.enterContext(TemporaryDirectory()))
        from document_app.tasks import execute
        self.enterContext(patch.object(execute, "apply_async", side_effect=lambda args, **kwargs: execute(*args)))
        self.enterContext(
            override_settings(MEDIA_ROOT=root / "media", GEMINI_API_KEY="", ALLOW_CLOUD_GENERATION=False)
        )
        self.enterContext(patch.object(vector_store, "_model", FakeEmbeddingModel()))
        self.fake_llm = self.enterContext(
            patch(
                "document_app.generation.local_generate", return_value="Synthetic inventory answer."
            )
        )
        self.configure_storage(root)
        self.alice, self.bob = [
            get_user_model().objects.create_user(email=f"{name}@example.test")
            for name in ("alice", "bob")
        ]
        self.alice_doc = self.upload(self.alice, "Amber sample.")
        self.bob_doc = self.upload(self.bob, "Violet sample.")
        self.client.force_authenticate(self.alice)

    def configure_storage(self, root):
        client = MagicMock()
        client.get_or_create_collection.return_value.get.return_value = {
            "ids": ["chunk"]
        }
        self.enterContext(patch.object(vector_store, "_client", client))

    def upload(self, owner, content):
        self.client.force_authenticate(owner)
        response = self.client.post(
            reverse("document-list-create"),
            {
                "title": self.title,
                "file_type": "txt",
                "file": SimpleUploadedFile("inventory.txt", content.encode()),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        return Document.objects.get(pk=response.data["id"], user=owner)
