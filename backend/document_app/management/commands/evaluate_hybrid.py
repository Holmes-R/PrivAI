"""Measure retrieval modes with the same synthetic corpus and workload."""

import json
import resource
from math import ceil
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


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[ceil(fraction * len(ordered)) - 1]


def rate(values):
    return sum(values) / len(values) if values else None


def supported_fixture(question, hits, names):
    """A fixed-position mocked answer, independent of the retrieved ranking."""
    gold = question["evidence"]
    if not gold:
        return None
    answer = "Synthetic answer " + " ".join(
        f"[Source {index}]" for index in range(1, len(gold) + 1)
    )
    valid = validate_citations(answer, hits)["supported"]
    locations = all(
        len(hits) >= index
        and hits[index - 1]["document_id"] == names[filename]
        and marker.lower() in hits[index - 1]["text"].lower()
        for index, (filename, marker) in enumerate(gold, 1)
    )
    return valid and locations


class Command(BaseCommand):
    help = "Compare vector, lexical and hybrid retrieval on synthetic documents."

    def add_arguments(self, parser):
        parser.add_argument("--repetitions", type=int, default=20)
        parser.add_argument("--output")

    def handle(self, repetitions=20, output=None, **options):
        if connection.vendor != "postgresql":
            raise CommandError("PostgreSQL is required.")
        if not 1 <= repetitions <= 1000:
            raise CommandError("Use 1–1000 repetitions.")

        user = get_user_model().objects.create_user(
            email=f"hybrid-eval-{perf_counter_ns()}@example.test"
        )
        embedder = HashingEmbedder()
        store = InMemoryStore()
        active = {}
        names = {}
        try:
            with TemporaryDirectory() as directory:
                for source in build_corpus(directory):
                    doc = Document.objects.create(
                        user=user,
                        title=source["title"],
                        file_type=source["kind"],
                        revision=1,
                        active_revision=1,
                        ingestion_status="ready",
                    )
                    names[source["filename"]] = doc.pk
                    active[doc.pk] = (1, doc.title, user.pk)
                    chunks = chunk_blocks(
                        upload_blocks(source["data"], source["kind"]),
                        document_id=doc.pk,
                        revision=1,
                        title=doc.title,
                        tokenizer=SimpleTokenizer(),
                        max_tokens=256,
                        overlap_tokens=32,
                    )
                    texts = [chunk.embedding_text(doc.title) for chunk in chunks]
                    batch = {
                        "ids": [chunk.chunk_id for chunk in chunks],
                        "documents": texts,
                        "metadatas": [
                            {
                                "doc_id": doc.pk,
                                "revision": 1,
                                "revision_key": f"{doc.pk}:1",
                                "page": chunk.page,
                                "section": chunk.section,
                            }
                            for chunk in chunks
                        ],
                    }
                    store.add(
                        batch["ids"],
                        texts,
                        embedder.encode(texts).tolist(),
                        batch["metadatas"],
                    )
                    save_batch(doc.pk, 1, batch)

            report = {
                "documents": len(names),
                "passages": SearchPassage.objects.filter(
                    document_id__in=active
                ).count(),
                "repetitions": repetitions,
                "backend": "PostgreSQL lexical; in-memory deterministic vector",
                "modes": {},
            }
            for mode in ("lexical", "vector", "hybrid"):
                cases = defaultdict(list)
                latencies = defaultdict(list)
                before_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                for _ in range(repetitions):
                    for question in PILOT_QUESTIONS:
                        start = perf_counter()
                        hits = retrieve(
                            user.pk,
                            question["question"],
                            5,
                            active,
                            embedder=embedder,
                            store=store,
                            mode=mode,
                        )
                        elapsed = (perf_counter() - start) * 1000
                        category = question["category"]
                        latencies[category].append(elapsed)
                        gold = question["evidence"]
                        recall = (
                            all(
                                any(
                                    hit["document_id"] == names[filename]
                                    and marker.lower() in hit["text"].lower()
                                    for hit in hits
                                )
                                for filename, marker in gold
                            )
                            if gold
                            else None
                        )
                        cases[category].append(
                            (
                                recall,
                                supported_fixture(question, hits, names),
                                not hits if not gold else None,
                            )
                        )
                after_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                report["modes"][mode] = {
                    category: {
                        "recall_at_5": rate(
                            [row[0] for row in rows if row[0] is not None]
                        ),
                        "supported_citation_rate": rate(
                            [row[1] for row in rows if row[1] is not None]
                        ),
                        "correct_refusals": rate(
                            [row[2] for row in rows if row[2] is not None]
                        ),
                        "p95_ms": percentile(latencies[category], 0.95),
                    }
                    for category, rows in cases.items()
                }
                report["modes"][mode]["peak_rss_kib"] = after_rss
                report["modes"][mode]["rss_growth_kib"] = max(0, after_rss - before_rss)
            rendered = json.dumps(report, indent=2, sort_keys=True)
            self.stdout.write(rendered)
            if output:
                with open(output, "w", encoding="utf-8") as stream:
                    stream.write(rendered + "\n")
        finally:
            user.delete()
