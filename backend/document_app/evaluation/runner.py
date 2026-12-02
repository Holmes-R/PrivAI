"""Run the synthetic retrieval evaluation for legacy and current pipelines."""

from __future__ import annotations

from tempfile import TemporaryDirectory

from document_app.chunking import chunk_blocks
from document_app.citations import validate_citations
from document_app.retrieval import retrieve
from document_app.uploads import upload_blocks, upload_text
from document_app.utils import chunk_text

from .corpus import build_corpus
from .dataset import QUESTIONS
from .embedding import HashingEmbedder, SimpleTokenizer
from .store import InMemoryStore

ANSWERABLE = [question for question in QUESTIONS if question["kind"] != "unanswerable"]
UNANSWERABLE = [question for question in QUESTIONS if question["kind"] == "unanswerable"]


def build_index(mode: str):
    embedder = HashingEmbedder()
    store = InMemoryStore()
    active = {}
    with TemporaryDirectory() as directory:
        corpus = build_corpus(directory)
    for document in corpus:
        document_id = document["id"]
        title = document["title"]
        if mode == "legacy":
            pieces = chunk_text(upload_text(document["data"], document["kind"]), 500, 50)
            ids = [f"doc{document_id}_c{index}" for index in range(len(pieces))]
            documents = [f"[{title}]: {piece}" for piece in pieces]
            metadatas = [
                {"document_id": document_id, "title": title} for _ in pieces
            ]
            active[document_id] = (0, title)
        else:
            chunks = chunk_blocks(
                upload_blocks(document["data"], document["kind"]),
                document_id=document_id,
                revision=1,
                title=title,
                tokenizer=SimpleTokenizer(),
                max_tokens=256,
                overlap_tokens=32,
            )
            ids = [chunk.chunk_id for chunk in chunks]
            documents = [chunk.embedding_text(title) for chunk in chunks]
            metadatas = []
            for chunk in chunks:
                metadata = {
                    "doc_id": document_id,
                    "revision": 1,
                    "revision_key": f"{document_id}:1",
                    "title": title,
                    "chunk_id": chunk.chunk_id,
                    "ordinal": chunk.ordinal,
                    "content_type": chunk.kind,
                }
                if chunk.page is not None:
                    metadata["page"] = chunk.page
                if chunk.section:
                    metadata["section"] = chunk.section
                metadatas.append(metadata)
            active[document_id] = (1, title)
        store.add(ids, documents, embedder.encode(documents).tolist(), metadatas)
    return embedder, store, active


def _location_matches(hit, question):
    page = question.get("expected_page")
    if page is not None and hit.get("page") != page:
        return False
    section = question.get("expected_section")
    return not (section and hit.get("section") != section)


def run_mode(mode, *, min_score=None, margin=None, dedupe=True, scope="global"):
    embedder, store, active = build_index(mode)
    by_filename = {}
    with TemporaryDirectory() as directory:
        for document in build_corpus(directory):
            by_filename[document["filename"]] = document["id"]
    details = []
    for question in QUESTIONS:
        document_id = by_filename.get(question["document"])
        if scope == "document" and document_id is not None:
            query_active = {document_id: active[document_id]}
        else:
            query_active = active
        hits = retrieve(
            0,
            question["question"],
            5,
            query_active,
            embedder=embedder,
            store=store,
            metric="cosine",
            min_score=min_score,
            margin=margin,
            dedupe=dedupe,
        )
        marker = (question.get("marker") or "").lower()
        recalled = bool(marker) and any(marker in hit["text"].lower() for hit in hits)
        supported = False
        location_ok = None
        if recalled:
            source_index = next(
                index
                for index, hit in enumerate(hits, start=1)
                if marker in hit["text"].lower()
            )
            answer = f"{question['marker']} [Source {source_index}]"
            supported = validate_citations(answer, hits)["supported"]
            hit = hits[source_index - 1]
            location_ok = _location_matches(hit, question)
        details.append(
            {
                "id": question["id"],
                "kind": question["kind"],
                "question": question["question"],
                "recalled": recalled,
                "supported": supported,
                "refused": len(hits) == 0,
                "location_ok": location_ok,
                "hits": [
                    {
                        "chunk_id": hit["chunk_id"],
                        "document_id": hit["document_id"],
                        "page": hit["page"],
                        "section": hit["section"],
                        "score": hit["score"],
                    }
                    for hit in hits
                ],
            }
        )

    answerable_details = [row for row in details if row["kind"] != "unanswerable"]
    unanswerable_details = [row for row in details if row["kind"] == "unanswerable"]
    located = [row for row in answerable_details if row["location_ok"] is not None]
    return {
        "mode": mode,
        "recall_at_5": round(
            sum(row["recalled"] for row in answerable_details)
            / max(1, len(answerable_details)),
            4,
        ),
        "supported_citation_rate": round(
            sum(row["supported"] for row in answerable_details)
            / max(1, len(answerable_details)),
            4,
        ),
        "correct_refusal_rate": round(
            sum(row["refused"] for row in unanswerable_details)
            / max(1, len(unanswerable_details)),
            4,
        ),
        "citation_location_accuracy": round(
            sum(bool(row["location_ok"]) for row in located) / max(1, len(located)),
            4,
        ),
        "details": details,
    }


def _calibration_row(**values):
    result = values.pop("result")
    return {
        **values,
        "recall_at_5": result["recall_at_5"],
        "supported_citation_rate": result["supported_citation_rate"],
        "correct_refusal_rate": result["correct_refusal_rate"],
        "citation_location_accuracy": result["citation_location_accuracy"],
    }


def calibrate(scope="global"):
    thresholds = []
    for threshold in (0.0, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35):
        result = run_mode(
            "current", min_score=threshold, margin=None, dedupe=True, scope=scope
        )
        thresholds.append(_calibration_row(min_score=threshold, result=result))
    margins = []
    for margin in (0.1, 0.15, 0.2, 0.25, 0.3, 0.35):
        result = run_mode(
            "current", min_score=None, margin=margin, dedupe=True, scope=scope
        )
        margins.append(_calibration_row(margin=margin, result=result))
    return {"thresholds": thresholds, "margins": margins}


def run_all(include_calibration=True, scope="global"):
    legacy = run_mode(
        "legacy", min_score=0.0, margin=1.0, dedupe=False, scope=scope
    )
    current = run_mode("current", scope=scope)
    result = {"scope": scope, "legacy": legacy, "current": current}
    if include_calibration:
        result["calibration"] = calibrate(scope=scope)
    return result


def markdown_report(result):
    lines = [
        "# Retrieval evaluation",
        "",
        (
            "Synthetic TXT, DOCX and PDF corpus. Deterministic hashing embedder; "
            "the harness measures chunking, filtering, deduplication and citation "
            "mechanics rather than the production neural model."
        ),
        "",
        "| Metric | Legacy | Current |",
        "|---|---:|---:|",
    ]
    for key, label in (
        ("recall_at_5", "Recall@5"),
        ("supported_citation_rate", "Supported citation rate"),
        ("correct_refusal_rate", "Correct refusal rate"),
        ("citation_location_accuracy", "Citation location accuracy"),
    ):
        lines.append(
            f"| {label} | {result['legacy'][key]:.2%} | {result['current'][key]:.2%} |"
        )
    if "calibration" in result:
        lines += [
            "",
            "## Cutoff calibration",
            "",
            "Absolute floor, holding the relative margin at its configured value:",
            "",
            "| min_score | Recall@5 | Supported citations | Correct refusals | Location |",
            "|---:|---:|---:|---:|---:|",
        ]
        for row in result["calibration"]["thresholds"]:
            lines.append(
                f"| {row['min_score']:.2f} | {row['recall_at_5']:.2%} | "
                f"{row['supported_citation_rate']:.2%} | "
                f"{row['correct_refusal_rate']:.2%} | "
                f"{row['citation_location_accuracy']:.2%} |"
            )
        lines += [
            "",
            "Relative margin, holding the absolute floor at its configured value:",
            "",
            "| margin | Recall@5 | Supported citations | Correct refusals | Location |",
            "|---:|---:|---:|---:|---:|",
        ]
        for row in result["calibration"]["margins"]:
            lines.append(
                f"| {row['margin']:.2f} | {row['recall_at_5']:.2%} | "
                f"{row['supported_citation_rate']:.2%} | "
                f"{row['correct_refusal_rate']:.2%} | "
                f"{row['citation_location_accuracy']:.2%} |"
            )
    lines += ["", "## Per-question results", "", "| Question | Kind | Recalled | Supported | Refused |", "|---|---|---|---|---|"]
    for mode in ("legacy", "current"):
        lines.append(f"| **{mode}** | | | | |")
        for row in result[mode]["details"]:
            lines.append(
                f"| {row['id']} | {row['kind']} | {row['recalled']} | "
                f"{row['supported']} | {row['refused']} |"
            )
    return "\n".join(lines) + "\n"
