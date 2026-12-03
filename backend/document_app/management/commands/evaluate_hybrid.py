"""Measure three retrieval modes on the same synthetic PostgreSQL corpus."""
import json
import resource
from collections import defaultdict
from tempfile import TemporaryDirectory
from time import perf_counter, perf_counter_ns

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from document_app.chunking import chunk_blocks
from document_app.citations import validate_citations
from document_app.evaluation.corpus import build_corpus
from document_app.evaluation.dataset import PILOT_QUESTIONS
from document_app.evaluation.embedding import HashingEmbedder, SimpleTokenizer
from document_app.evaluation.store import InMemoryStore
from document_app.lexical import save_batch
from document_app.models import Document, SearchPassage
from document_app.retrieval import retrieve
from document_app.uploads import upload_blocks


class Command(BaseCommand):
    help = "Compare vector, lexical and hybrid search with synthetic files."

    def add_arguments(self, parser):
        parser.add_argument("--repetitions", type=int, default=20)
        parser.add_argument("--output")

    def handle(self, repetitions=20, output=None, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required for lexical evaluation.")
        if repetitions < 1 or repetitions > 1000:
            raise CommandError("Use 1–1000 repetitions.")
        user = get_user_model().objects.create_user(email=f"hybrid-eval-{perf_counter_ns()}@example.test")
        embedder = HashingEmbedder()
        store = InMemoryStore()
        active = {}
        by_name = {}
        try:
            with TemporaryDirectory() as directory:
                for source in build_corpus(directory):
                    doc = Document.objects.create(user=user, title=source["title"], file_type=source["kind"],
                                                  revision=1, active_revision=1, ingestion_status="ready")
                    by_name[source["filename"]] = doc.pk
                    active[doc.pk] = (1, doc.title, user.pk)
                    chunks = chunk_blocks(upload_blocks(source["data"], source["kind"]),
                        document_id=doc.pk, revision=1, title=doc.title,
                        tokenizer=SimpleTokenizer(), max_tokens=256, overlap_tokens=32)
                    texts = [chunk.embedding_text(doc.title) for chunk in chunks]
                    batch = {"ids": [chunk.chunk_id for chunk in chunks], "documents": texts,
                             "metadatas": [{"doc_id": doc.pk, "revision": 1, "revision_key": f"{doc.pk}:1",
                                            "page": chunk.page, "section": chunk.section}
                                           for chunk in chunks]}
                    store.add(batch["ids"], texts, embedder.encode(texts).tolist(), batch["metadatas"])
                    save_batch(doc.pk, 1, batch)
            report = {"documents": len(by_name), "passages": SearchPassage.objects.filter(document_id__in=active).count(),
                      "repetitions": repetitions, "modes": {}}
            for mode in ("lexical", "vector", "hybrid"):
                cases = defaultdict(list)
                latencies = []
                for _ in range(repetitions):
                    for question in PILOT_QUESTIONS:
                        start = perf_counter()
                        hits = retrieve(user.pk, question["question"], 5, active, embedder=embedder,
                                        store=store, mode=mode)
                        latencies.append((perf_counter() - start) * 1000)
                        gold = question["evidence"]
                        recalled = all(any(hit["document_id"] == by_name[name] and marker.lower() in hit["text"].lower()
                                           for hit in hits) for name, marker in gold)
                        supported = recalled and all(validate_citations(f"[Source {index + 1}]", hits)["supported"]
                            for index, hit in enumerate(hits) if any(hit["document_id"] == by_name[name]
                                and marker.lower() in hit["text"].lower() for name, marker in gold))
                        cases[question["category"]].append((recalled if gold else None,
                            supported if gold else None, not hits if not gold else None))
                report["modes"][mode] = {category: {
                    "recall_at_5": mean(row[0] for row in rows),
                    "supported_citation_rate": mean(row[1] for row in rows),
                    "correct_refusals": mean(row[2] for row in rows),
                } for category, rows in cases.items()}
                report["modes"][mode]["p95_ms"] = sorted(latencies)[int(0.95 * (len(latencies) - 1))]
            report["max_rss_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            result = json.dumps(report, indent=2, sort_keys=True)
            self.stdout.write(result)
            if output:
                with open(output, "w", encoding="utf-8") as file:
                    file.write(result + "\n")
        finally:
            user.delete()


def mean(values):
    chosen = [value for value in values if value is not None]
    return sum(chosen) / len(chosen) if chosen else None


