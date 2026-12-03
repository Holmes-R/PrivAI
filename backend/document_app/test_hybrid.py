from django.test import SimpleTestCase

from .lexical import fuse, identifiers


class HybridRankingTests(SimpleTestCase):
    def test_identifier_boundaries_and_rank_fusion(self):
        self.assertEqual(identifiers("Find PO-2026-0042"), ["po-2026-0042"])
        self.assertNotIn("po-2026-0042", identifiers("PO-2026-00420"))
        first = {"document_id": 1, "revision": 2, "chunk_id": "a", "text": "alpha", "score": 0.8}
        second = {"document_id": 1, "revision": 2, "chunk_id": "b", "text": "beta", "score": 0.7}
        ranked = fuse([[first, second], [second, first]], 2)
        self.assertEqual([hit["chunk_id"] for hit in ranked], ["a", "b"])
        self.assertEqual(len(ranked), 2)
