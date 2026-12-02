"""Minimal in-memory subset of the Chroma collection API for evaluation."""

from __future__ import annotations

import numpy as np


def _matches(metadata, where):
    if not where:
        return True
    if "$or" in where:
        return any(_matches(metadata, clause) for clause in where["$or"])
    if "$and" in where:
        return all(_matches(metadata, clause) for clause in where["$and"])
    for key, condition in where.items():
        if isinstance(condition, dict) and "$in" in condition:
            if metadata.get(key) not in condition["$in"]:
                return False
        elif metadata.get(key) != condition:
            return False
    return True


class InMemoryStore:
    def __init__(self):
        self.rows = []

    def add(self, ids, documents, embeddings, metadatas):
        for index, chunk_id in enumerate(ids):
            self.rows.append(
                {
                    "id": chunk_id,
                    "document": documents[index],
                    "embedding": np.asarray(embeddings[index], dtype=np.float32),
                    "metadata": metadatas[index],
                }
            )

    def query(self, query_embeddings, n_results, where=None, include=None):
        query = np.asarray(query_embeddings[0], dtype=np.float32)
        scored = []
        for row in self.rows:
            if not _matches(row["metadata"], where):
                continue
            similarity = float(np.dot(query, row["embedding"]))
            scored.append((1.0 - similarity, row))
        scored.sort(key=lambda pair: pair[0])
        top = scored[:n_results]
        return {
            "ids": [[row["id"] for _, row in top]],
            "documents": [[row["document"] for _, row in top]],
            "metadatas": [[row["metadata"] for _, row in top]],
            "distances": [[distance for distance, _ in top]],
        }

    def get(self, ids=None, where=None, include=None):
        rows = [
            row
            for row in self.rows
            if (ids is None or row["id"] in ids) and _matches(row["metadata"], where)
        ]
        return {
            "ids": [row["id"] for row in rows],
            "documents": [row["document"] for row in rows],
            "metadatas": [row["metadata"] for row in rows],
        }
