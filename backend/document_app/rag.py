"""Prepare generation inputs from resources authorized by the Django views."""

import re

from .generation import GenerationInput
from .utils import extract_text_from_file
from .vector_store import get_embedding_model, get_user_collection


def question_input(user_id, question, n_results, document_id, history):
    model = get_embedding_model()
    results = get_user_collection(user_id).query(
        query_embeddings=model.encode([question]).tolist(),
        n_results=n_results,
        where={"document_id": document_id} if document_id is not None else None,
        include=["documents", "metadatas", "distances"],
    )
    sources = []
    excerpts = []
    for text, meta, distance in zip(
        results["documents"][0], results["metadatas"][0], results["distances"][0]
    ):
        if not text.strip() or sum(
            c.isprintable() or c.isspace() for c in text
        ) < 0.8 * len(text):
            continue
        text = text[:2000]
        title = meta.get("title", "")
        excerpts.append(f"[Source {len(excerpts) + 1} - {title}] {text}")
        sources.append(
            {
                "text": text,
                "title": title,
                "document_id": meta.get("document_id"),
                "score": round(1 - distance, 4),
            }
        )
    evidence = "\n\n".join(excerpts)
    turns = [f"Question: {q[:2000]}\nAnswer: {a[:1500]}" for q, a in reversed(history)]
    conversation = "Prior conversation:\n" + "\n".join(turns) if turns else ""
    return GenerationInput(
        f"Answer using only the sources. Use Markdown and cite [Source N].\nQuestion: {question}",
        evidence,
        sources,
        conversation,
    )


def document_input(doc, action):
    text = extract_text_from_file(doc.file.path, doc.file_type) if doc.file else ""
    if action == "summary":
        return GenerationInput(
            "Summarize the document in 3–5 concise bullet points.", text[:8000]
        )
    return GenerationInput(
        "Suggest four specific questions, one per line.", text[:6000]
    )


def global_suggestions_input(docs):
    samples = []
    for doc in docs:
        if doc.file:
            text = extract_text_from_file(doc.file.path, doc.file_type)[:1500]
            if text.strip():
                samples.append(f"{doc.title}\n{text}")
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
