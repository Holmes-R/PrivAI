"""Prepare generation inputs from resources authorized by the Django views."""

import re

from django.conf import settings
from django.db import connections

from .citations import compact_citation
from .generation import GenerationInput
from .retrieval import retrieve, still_active


def question_input(user_id, question, n_results, active, history):
    sources = []
    excerpts = []
    hits = retrieve(user_id, question, n_results, active)
    # This function runs in the generation pool, outside Django's request cleanup.
    try:
        hits = still_active(hits, user_id)
    finally:
        connections["default"].close()
    for hit in hits:
        text = hit["text"]
        if not text.strip() or sum(
            c.isprintable() or c.isspace() for c in text
        ) < 0.8 * len(text):
            continue
        text = text[:2000]
        location = []
        if hit.get("page") is not None:
            location.append(f"page {hit['page']}")
        if hit.get("section"):
            location.append(hit["section"])
        label = f" - {hit['title']}"
        if location:
            label += f" ({', '.join(location)})"
        number = len(excerpts) + 1
        excerpts.append(f"[Source {number}{label}] {text}")
        sources.append(compact_citation(hit, number))
    evidence = "\n\n".join(excerpts)
    turns = [f"Question: {q[:2000]}\nAnswer: {a[:1500]}" for q, a in reversed(history)]
    conversation = "Prior conversation:\n" + "\n".join(turns) if turns else ""
    return GenerationInput(
        "Answer using only the sources below. Cite every factual claim with "
        "[Source N]. If the sources do not contain the answer, say you do not "
        "know instead of guessing. Use Markdown.\n"
        f"Question: {question}",
        evidence,
        sources,
        conversation,
    )


def document_input(doc, action, text):
    if action == "summary":
        return GenerationInput(
            "Summarize the document in 3–5 concise bullet points.",
            text[: settings.SUMMARY_INPUT_CHARS],
        )
    return GenerationInput(
        "Suggest four specific questions, one per line.",
        text[: settings.SUGGESTION_INPUT_CHARS],
    )


def global_suggestions_input(docs, texts):
    samples = []
    for doc in docs:
        text = texts.get(doc.pk, "")
        if text.strip():
            samples.append(
                f"{doc.title}\n{text[: settings.GLOBAL_SUGGESTION_INPUT_CHARS]}"
            )
    return GenerationInput(
        "Suggest six questions across the documents, one per line.",
        "\n\n".join(samples),
    )


def questions_from_lines(text, limit):
    lines = [
        re.sub(r"^\s*(?:\d+[.)]|[-*])\s+", "", line).strip()
        for line in text.splitlines()
    ]
    return list(dict.fromkeys(line for line in lines if line))[:limit]
