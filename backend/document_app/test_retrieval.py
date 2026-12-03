from unittest.mock import Mock, patch

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from feedback_app.models import ChatHistory

from . import vector_store
from .chunking import Block, chunk_blocks, token_count
from .citations import (
    compact_citation,
    normalize_history_source,
    validate_citations,
)
from .evaluation.corpus import docx_bytes, pdf_bytes
from .evaluation.embedding import HashingEmbedder, SimpleTokenizer
from .evaluation.store import InMemoryStore
from .retrieval import (
    collection_metric,
    dedupe_hits,
    retrieve,
    score_from_distance,
    select_hits,
)
from .test_support import DocumentAPIFixture
from .uploads import upload_blocks


def chunk(*, document_id=1, revision=1, text="Alpha evidence.", page=None, section="S"):
    return {
        "document_id": document_id,
        "revision": revision,
        "chunk_id": f"d{document_id}:r{revision}:c0000:hash",
        "title": "Synthetic",
        "page": page,
        "section": section,
        "content_type": "text",
        "text": text,
        "excerpt": text[:400],
        "score": 1.0,
        "metric": "cosine",
        "open_url": f"/api/documents/{document_id}/source/x/",
    }


class ChunkingTests(TestCase):
    def test_chunks_fit_the_embedding_budget_including_the_title_prefix(self):
        blocks = [Block(text="alpha " * 4000, section="Long section")]
        chunks = chunk_blocks(
            blocks,
            document_id=7,
            revision=3,
            title="A fairly long synthetic title",
            tokenizer=SimpleTokenizer(),
            max_tokens=64,
            overlap_tokens=8,
        )
        self.assertGreater(len(chunks), 1)
        for item in chunks:
            self.assertLessEqual(
                token_count(item.embedding_text("A fairly long synthetic title"), SimpleTokenizer()),
                64,
            )
            self.assertTrue(item.text.strip())

    def test_a_pathological_title_cannot_break_the_budget(self):
        blocks = [Block(text="alpha beta gamma delta epsilon zeta eta theta.", section="S")]
        chunks = chunk_blocks(
            blocks,
            document_id=1,
            revision=1,
            title="word " * 200,
            tokenizer=SimpleTokenizer(),
            max_tokens=8,
            overlap_tokens=0,
        )
        self.assertTrue(chunks)
        for item in chunks:
            self.assertLessEqual(
                token_count(item.embedding_text("word " * 200), SimpleTokenizer()), 8
            )

    def test_ids_are_stable_per_revision_and_change_with_the_revision(self):
        blocks = [Block(text="Alpha beta gamma.", section="S")]
        first = chunk_blocks(
            blocks, document_id=1, revision=1, title="T", tokenizer=SimpleTokenizer()
        )
        again = chunk_blocks(
            blocks, document_id=1, revision=1, title="T", tokenizer=SimpleTokenizer()
        )
        newer = chunk_blocks(
            blocks, document_id=1, revision=2, title="T", tokenizer=SimpleTokenizer()
        )
        self.assertEqual([c.chunk_id for c in first], [c.chunk_id for c in again])
        self.assertNotEqual(first[0].chunk_id, newer[0].chunk_id)

    def test_legacy_revision_keeps_legacy_ids(self):
        blocks = [Block(text="Alpha.", section="S")]
        chunks = chunk_blocks(
            blocks, document_id=4, revision=0, title="T", tokenizer=SimpleTokenizer()
        )
        self.assertEqual(chunks[0].chunk_id, "doc4_c0")

    def test_docx_headings_and_tables_are_preserved(self):
        data = docx_bytes(
            [
                ("heading", 1, "Travel Policy"),
                ("heading", 2, "Ground Transport"),
                ("table", [["Region", "Limit"], ["EMEA", "120 EUR"]]),
            ]
        )
        blocks = upload_blocks(data, "docx")
        table = next(block for block in blocks if block.kind == "table")
        self.assertEqual(table.section, "Travel Policy > Ground Transport")
        self.assertIn("EMEA", table.text)

    def test_pdf_pages_are_preserved(self):
        data = pdf_bytes([["First page"], ["Purchase order PO-2026-0042"]])
        blocks = upload_blocks(data, "pdf")
        self.assertEqual([block.page for block in blocks], [1, 2])
        chunks = chunk_blocks(
            blocks, document_id=1, revision=1, title="Contract", tokenizer=SimpleTokenizer()
        )
        self.assertIn(2, {item.page for item in chunks})


class RetrievalTests(TestCase):
    def build(self, rows):
        embedder = HashingEmbedder()
        store = InMemoryStore()
        store.add(
            [row["chunk_id"] for row in rows],
            [row["text"] for row in rows],
            embedder.encode([row["text"] for row in rows]).tolist(),
            [row["metadata"] for row in rows],
        )
        return embedder, store

    def test_metric_conversion_is_explicit(self):
        self.assertEqual(score_from_distance(0.0, "cosine"), 1.0)
        self.assertEqual(score_from_distance(0.25, "cosine"), 0.75)
        self.assertEqual(score_from_distance(1.0, "l2"), 0.5)
        self.assertEqual(score_from_distance(None, "cosine"), 0.0)

    def test_existing_collection_metadata_overrides_the_default(self):
        from types import SimpleNamespace

        self.assertEqual(
            collection_metric(SimpleNamespace(metadata={"hnsw:space": "l2"}), "cosine"),
            "l2",
        )
        self.assertEqual(
            collection_metric(SimpleNamespace(metadata=None), "cosine"), "cosine"
        )

    def test_only_the_active_revision_is_retrieved(self):
        embedder, store = self.build(
            [
                {
                    "chunk_id": "current",
                    "text": "Alpha refund policy thirty days.",
                    "metadata": {
                        "doc_id": 1,
                        "revision": 2,
                        "revision_key": "1:2",
                        "title": "Policy",
                    },
                },
                {
                    "chunk_id": "stale",
                    "text": "Alpha refund policy thirty days.",
                    "metadata": {
                        "doc_id": 1,
                        "revision": 1,
                        "revision_key": "1:1",
                        "title": "Policy",
                    },
                },
            ]
        )
        hits = retrieve(
            0,
            "refund policy thirty days",
            5,
            {1: (2, "Policy")},
            embedder=embedder,
            store=store,
            min_score=0.0,
            margin=1.0,
        )
        self.assertEqual([hit["chunk_id"] for hit in hits], ["current"])

    def test_legacy_filter_still_serves_revision_zero(self):
        embedder, store = self.build(
            [
                {
                    "chunk_id": "doc1_c0",
                    "text": "Alpha refund policy thirty days.",
                    "metadata": {"document_id": 1, "title": "Policy"},
                }
            ]
        )
        hits = retrieve(
            0,
            "refund policy thirty days",
            5,
            {1: (0, "Policy")},
            embedder=embedder,
            store=store,
            min_score=0.0,
            margin=1.0,
        )
        self.assertEqual(hits[0]["revision"], 0)
        self.assertEqual(hits[0]["chunk_id"], "doc1_c0")

    def test_overlapping_evidence_is_deduplicated(self):
        duplicate = "Alpha beta gamma delta epsilon zeta eta theta."
        hits = [chunk(text=duplicate), chunk(text=duplicate)]
        hits[1]["chunk_id"] = "second"
        self.assertEqual(len(dedupe_hits(hits)), 1)

    def test_absolute_floor_and_relative_margin(self):
        high = chunk(text="alpha")
        high["score"] = 0.9
        near = chunk(text="beta")
        near["score"] = 0.7
        low = chunk(text="gamma")
        low["score"] = 0.1
        self.assertEqual(
            [hit["score"] for hit in select_hits([high, near, low], 5, min_score=0.2, margin=0.1)],
            [0.9],
        )
        self.assertEqual(
            [hit["score"] for hit in select_hits([high, near, low], 5, min_score=0.0, margin=0.5)],
            [0.9, 0.7],
        )
        self.assertEqual(select_hits([low], 5, min_score=0.2, margin=0.5), [])

    def test_unanswerable_queries_are_refused_after_calibration(self):
        embedder, store = self.build(
            [
                {
                    "chunk_id": "c1",
                    "text": "Employees book travel through the approved portal.",
                    "metadata": {
                        "doc_id": 1,
                        "revision": 1,
                        "revision_key": "1:1",
                        "title": "Travel",
                    },
                }
            ]
        )
        hits = retrieve(
            0,
            "How many weeks of parental leave are offered?",
            5,
            {1: (1, "Travel")},
            embedder=embedder,
            store=store,
            min_score=0.2,
            margin=0.5,
        )
        self.assertEqual(hits, [])


class CitationTests(TestCase):
    def test_unknown_source_numbers_are_rejected(self):
        sources = [compact_citation(chunk())]
        self.assertTrue(validate_citations("Answer [Source 1]", sources)["supported"])
        result = validate_citations("Answer [Source 1][Source 9]", sources)
        self.assertFalse(result["supported"])
        self.assertEqual(result["invalid"], [9])

    def test_legacy_history_sources_are_normalized(self):
        documents = {1: {"revision": 2, "title": "Policy"}}
        current = normalize_history_source(
            {"document_id": 1, "revision": 2, "chunk_id": "c", "text": "current"},
            documents,
        )
        superseded = normalize_history_source(
            {"document_id": 1, "revision": 1, "chunk_id": "old", "text": "old"},
            documents,
        )
        removed = normalize_history_source(
            {"document_id": 9, "revision": 1, "text": "gone"}, documents
        )
        legacy = normalize_history_source(
            {"document_id": 1, "revision": 2, "title": "Policy", "text": "legacy text"},
            documents,
        )
        self.assertEqual(current["status"], "available")
        self.assertIn("open_url", current)
        self.assertEqual(superseded["status"], "superseded")
        self.assertEqual(removed["status"], "removed")
        self.assertEqual(legacy["status"], "available")
        self.assertTrue(legacy["legacy"])
        self.assertNotIn("open_url", legacy)
        self.assertEqual(legacy["excerpt"], "legacy text")


class CitationAPITests(DocumentAPIFixture):
    def test_generated_citation_ids_are_validated_against_evidence(self):
        hit = chunk(document_id=self.alice_doc.pk)
        self.fake_llm.return_value = "Answer [Source 1]"
        with patch("document_app.rag.retrieve", return_value=[hit]):
            valid = self.client.post(
                "/api/documents/ask/", {"question": "Which?"}, format="json"
            )
            self.fake_llm.return_value = "Answer [Source 9]"
            invalid = self.client.post(
                "/api/documents/ask/", {"question": "Which?"}, format="json"
            )
        self.assertEqual(valid.status_code, 200)
        self.assertTrue(valid.data["citation_validation"]["supported"])
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(invalid.data["citation_validation"]["invalid"], [9])
        self.assertFalse(invalid.data["citation_validation"]["supported"])


class SourceAuthorizationTests(DocumentAPIFixture):
    def setUp(self):
        super().setUp()
        self.doc = self.alice_doc
        self.chunk_id = f"d{self.doc.pk}:r1:c0000:abc"
        self.collection = Mock()
        self.collection.get.return_value = {
            "ids": [self.chunk_id],
            "documents": ["Amber sample."],
            "metadatas": [
                {
                    "doc_id": self.doc.pk,
                    "revision": 1,
                    "page": 2,
                    "section": "Sample > Details",
                }
            ],
        }
        self.enterContext(
            patch("document_app.views.get_user_collection", return_value=self.collection)
        )

    def url(self, chunk_id=None):
        return reverse("document-source", args=[self.doc.pk, chunk_id or self.chunk_id])

    def test_owner_opens_the_current_passage(self):
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["excerpt"], "Amber sample.")
        self.assertEqual(response.data["page"], 2)
        self.assertEqual(response.data["section"], "Sample > Details")

    def test_other_users_cannot_open_the_passage(self):
        self.client.force_authenticate(self.bob)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.collection.get.assert_not_called()

    def test_removed_passage_is_reported(self):
        self.collection.get.return_value = {"ids": [], "documents": [], "metadatas": []}
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.data["outcome"], "source_removed")

    def test_superseded_passage_is_reported(self):
        self.collection.get.return_value["metadatas"][0]["revision"] = 0
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 410)
        self.assertEqual(response.data["outcome"], "source_superseded")

    def test_missing_index_is_reported_without_leaking_details(self):
        self.collection.get.side_effect = RuntimeError("synthetic index diagnostic")
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 503)
        self.assertNotContains(response, "synthetic index diagnostic", status_code=503)


class HistoryCompatibilityTests(DocumentAPIFixture):
    def test_legacy_and_superseded_sources_are_marked(self):
        ChatHistory.objects.create(
            user=self.alice,
            document=self.alice_doc,
            question="New",
            answer="Answer",
            sources=[
                {
                    "document_id": self.alice_doc.pk,
                    "revision": 1,
                    "chunk_id": f"d{self.alice_doc.pk}:r1:c0000:abc",
                    "title": self.title,
                    "excerpt": "new excerpt",
                },
                {
                    "document_id": self.alice_doc.pk,
                    "revision": 0,
                    "chunk_id": "doc1_c0",
                    "title": self.title,
                    "text": "old revision text",
                },
                {
                    "document_id": 999,
                    "revision": 1,
                    "chunk_id": "gone",
                    "title": "Removed",
                    "excerpt": "gone",
                },
                {
                    "document_id": self.alice_doc.pk,
                    "revision": 1,
                    "title": self.title,
                    "text": "legacy full text",
                },
            ],
        )
        response = self.client.get(reverse("chat-history"))
        self.assertEqual(response.status_code, 200)
        sources = response.data["results"][0]["sources"]
        self.assertEqual(
            [source["status"] for source in sources],
            ["available", "superseded", "removed", "available"],
        )
        self.assertEqual(sources[3]["excerpt"], "legacy full text")
        self.assertTrue(sources[3]["legacy"])
        self.assertNotIn("open_url", sources[1])
        self.assertNotIn("open_url", sources[2])


class ReindexTests(DocumentAPIFixture):
    def test_reindex_builds_a_new_revision_with_the_current_format(self):
        doc = self.alice_doc
        doc.chunk_format = 0
        doc.save(update_fields=["chunk_format"])
        call_command("reindex_documents", document=doc.pk, run=True)
        doc.refresh_from_db()
        self.assertEqual(doc.active_revision, 2)
        self.assertEqual(doc.chunk_format, 2)
        collection = vector_store.get_user_collection(self.alice.pk)
        metadata = collection.upsert.call_args.kwargs["metadatas"][0]
        self.assertNotIn("document_id", metadata)
        self.assertEqual(metadata["revision_key"], f"{doc.pk}:2")

    def test_dry_run_does_not_change_the_document(self):
        doc = self.alice_doc
        doc.chunk_format = 0
        doc.save(update_fields=["chunk_format"])
        call_command("reindex_documents", document=doc.pk, dry_run=True)
        doc.refresh_from_db()
        self.assertEqual(doc.active_revision, 1)
        self.assertEqual(doc.chunk_format, 0)
