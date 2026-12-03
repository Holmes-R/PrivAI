from unittest import skipUnless
from unittest.mock import patch
from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, override_settings

from .access import active_documents
from .lexical import candidates, fuse, identifiers
from .models import SearchPassage
from .test_support import DocumentAPIFixture


class HybridRankingTests(SimpleTestCase):
    def test_identifier_boundaries_and_rank_fusion(self):
        self.assertEqual(identifiers("Find PO-2026-0042"), ["po-2026-0042"])
        self.assertNotIn("po-2026-0042", identifiers("PO-2026-00420"))
        first = {
            "document_id": 1,
            "revision": 2,
            "chunk_id": "a",
            "text": "alpha",
            "score": 0.8,
        }
        second = {
            "document_id": 1,
            "revision": 2,
            "chunk_id": "b",
            "text": "beta",
            "score": 0.7,
        }
        ranked = fuse([[first, second], [second, first]], 2)
        self.assertEqual([hit["chunk_id"] for hit in ranked], ["a", "b"])
        self.assertEqual(len(ranked), 2)
        self.assertEqual(identifiers("Invoice 123456"), ["123456"])
        self.assertEqual(identifiers("Code A_9/B"), ["a_9/b"])


@skipUnless(connection.vendor == "postgresql", "PostgreSQL full-text search")
class AuthorizedLexicalTests(DocumentAPIFixture):
    @override_settings(SEARCH_MODE="lexical")
    def test_workspace_and_revision_filter_before_ranking(self):
        from django.urls import reverse

        self.assertTrue(SearchPassage.objects.filter(document=self.alice_doc).exists())
        self.assertEqual(
            [
                hit["document_id"]
                for hit in candidates("Amber sample", active_documents(self.alice), 5)
            ],
            [self.alice_doc.pk],
        )
        self.assertEqual(
            [
                hit["document_id"]
                for hit in self.client.post(
                    reverse("search"), {"query": "Amber sample"}
                ).data["results"]
            ],
            [self.alice_doc.pk],
        )
        self.alice_doc.active_revision = None
        self.alice_doc.save(update_fields=["active_revision"])
        self.assertEqual(
            candidates("Amber sample", active_documents(self.alice), 5), []
        )

    def test_backfill_pages_and_replay(self):
        SearchPassage.objects.filter(document=self.alice_doc).delete()
        page = {
            "ids": ["synthetic-1"],
            "documents": ["[Sample inventory] Amber sample."],
            "metadatas": [{"doc_id": self.alice_doc.pk, "revision": 1}],
        }

        def get(*, limit, offset, **kwargs):
            self.assertEqual(limit, 1)
            return (
                page if offset == 0 else {"ids": [], "documents": [], "metadatas": []}
            )

        self.alice_doc.chunk_count = 1
        self.alice_doc.save(update_fields=["chunk_count"])
        with patch(
            "document_app.management.commands.backfill_search_passages.get_user_collection"
        ) as collection:
            collection.return_value.get.side_effect = get
            for _ in range(2):
                call_command(
                    "backfill_search_passages",
                    document=self.alice_doc.pk,
                    batch_size=1,
                    stdout=StringIO(),
                )
        self.assertEqual(
            SearchPassage.objects.filter(document=self.alice_doc).count(), 1
        )

    def test_numeric_identifier_is_exact_and_scoped(self):
        from .lexical import save_batch

        for doc, value in ((self.alice_doc, "83740162"), (self.bob_doc, "83740163")):
            save_batch(
                doc.pk, 1,
                {"ids": [f"audit-{doc.pk}"],
                 "documents": [f"Audit record {value} is approved."],
                 "metadatas": [{"doc_id": doc.pk, "revision": 1}]},
            )
        self.assertEqual(
            [hit["document_id"] for hit in candidates("83740162", active_documents(self.alice), 5)],
            [self.alice_doc.pk],
        )
        self.assertEqual(candidates("83740163", active_documents(self.alice), 5), [])
