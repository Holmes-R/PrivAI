"""Dependency-free deterministic embedder for the evaluation harness."""

from __future__ import annotations

import hashlib
import re

import numpy as np

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for",
    "from", "has", "have", "how", "i", "in", "is", "it", "of", "on", "or",
    "should", "that", "the", "their", "this", "to", "was", "what", "when",
    "where", "which", "who", "why", "with",
}


class SimpleTokenizer:
    model_max_length = 512

    def encode(self, text, add_special_tokens=False):
        return _TOKEN.findall(text.lower())


class HashingEmbedder:
    """Hashed bag-of-words vectors; deterministic across machines and runs."""

    def __init__(self, dimensions=512):
        self.dimensions = dimensions

    def encode(self, texts, normalize_embeddings=False):
        rows = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row_index, text in enumerate(texts):
            for token in _TOKEN.findall(text.lower()):
                if token in _STOPWORDS or len(token) == 1:
                    continue
                digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "big") % self.dimensions
                sign = 1.0 if digest[4] & 1 else -1.0
                rows[row_index, index] += sign
        norms = np.linalg.norm(rows, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return rows / norms
