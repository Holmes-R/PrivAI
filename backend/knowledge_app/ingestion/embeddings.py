"""Typed embedding providers.

Production uses OpenAI ``text-embedding-3-small``. Local development and the
deterministic test suite use a hashing embedder with the same dimensions so the
pipeline, storage and retrieval code are identical. A provider failure is
raised as ``EmbeddingError`` with a fixed, content-free message.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from dataclasses import dataclass

from django.conf import settings

TOKEN_RE = re.compile(r'[a-zA-Z0-9_]+')


class EmbeddingError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    dimensions: int


def _normalize(vector):
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude == 0:
        return vector
    return [value / magnitude for value in vector]


class HashingEmbedder:
    """Deterministic bag-of-tokens embedding for tests and offline development."""

    def __init__(self, model='hashing-1536', dimensions=1536):
        self.model = model
        self.dimensions = dimensions

    def embed(self, texts):
        vectors = []
        for text in texts:
            vector = [0.0] * self.dimensions
            tokens = TOKEN_RE.findall((text or '').lower())
            for position, token in enumerate(tokens):
                digest = hashlib.blake2b(
                    token.encode('utf-8'), digest_size=8
                ).digest()
                index = int.from_bytes(digest[:4], 'big') % self.dimensions
                sign = 1.0 if digest[4] & 1 else -1.0
                vector[index] += sign
                if position:
                    bigram = f'{tokens[position - 1]}_{token}'
                    digest = hashlib.blake2b(
                        bigram.encode('utf-8'), digest_size=8
                    ).digest()
                    index = int.from_bytes(digest[:4], 'big') % self.dimensions
                    vector[index] += 0.5 if digest[4] & 1 else -0.5
            vectors.append(_normalize(vector))
        return vectors


class OpenAIEmbedder:
    def __init__(self, model=None, dimensions=None, api_key=None):
        self.model = model or settings.OPENAI_EMBEDDING_MODEL
        self.dimensions = dimensions or settings.OPENAI_EMBEDDING_DIMENSIONS
        self.api_key = api_key or settings.OPENAI_API_KEY
        if not self.api_key:
            raise EmbeddingError(
                'embedding_not_configured',
                'The embedding provider is not configured.',
            )

    def _client(self):
        try:
            from openai import OpenAI
        except ImportError:
            raise EmbeddingError(
                'embedding_not_configured',
                'The embedding provider library is not installed.',
            )
        return OpenAI(
            api_key=self.api_key,
            timeout=settings.INGESTION_EMBEDDING_TIMEOUT_SECONDS,
            max_retries=0,
        )

    def embed(self, texts):
        client = self._client()
        vectors = []
        for text in texts:
            vectors.append(self._embed_one(client, text))
        return vectors

    def _embed_one(self, client, text):
        attempts = max(1, settings.INGESTION_EMBEDDING_MAX_RETRIES + 1)
        last_error = None
        for attempt in range(attempts):
            try:
                response = client.embeddings.create(
                    model=self.model,
                    input=text,
                    dimensions=self.dimensions,
                )
                vector = list(response.data[0].embedding)
                if len(vector) != self.dimensions:
                    raise EmbeddingError(
                        'embedding_dimension_mismatch',
                        'The embedding provider returned an unexpected dimension.',
                    )
                return vector
            except EmbeddingError:
                raise
            except Exception as error:  # provider exceptions are not leaked
                last_error = error
                if attempt + 1 < attempts:
                    time.sleep(min(2 ** attempt, 8))
        raise EmbeddingError(
            'embedding_unavailable',
            'The embedding provider is temporarily unavailable.',
        ) from last_error


def get_embedder():
    provider = (settings.EMBEDDING_PROVIDER or 'auto').lower()
    if provider == 'auto':
        provider = 'openai' if settings.OPENAI_API_KEY else 'hashing'
    if provider == 'hashing':
        return HashingEmbedder(dimensions=settings.OPENAI_EMBEDDING_DIMENSIONS)
    if provider == 'openai':
        return OpenAIEmbedder()
    raise EmbeddingError(
        'embedding_not_configured',
        'The embedding provider configuration is invalid.',
    )


def embed_texts(texts, *, on_progress=None):
    """Embed texts in bounded batches with retries handled by the provider."""
    texts = list(texts)
    if not texts:
        return EmbeddingResult(
            vectors=[],
            model=getattr(get_embedder(), 'model', 'unknown'),
            dimensions=settings.OPENAI_EMBEDDING_DIMENSIONS,
        )
    embedder = get_embedder()
    batch_size = max(1, settings.INGESTION_EMBEDDING_BATCH_SIZE)
    vectors = []
    total = len(texts)
    for start in range(0, total, batch_size):
        batch = texts[start:start + batch_size]
        batch_vectors = embedder.embed(batch)
        if len(batch_vectors) != len(batch):
            raise EmbeddingError(
                'embedding_count_mismatch',
                'The embedding provider returned an unexpected result count.',
            )
        vectors.extend(batch_vectors)
        if on_progress:
            on_progress(len(vectors), total)
    return EmbeddingResult(
        vectors=vectors,
        model=embedder.model,
        dimensions=getattr(
            embedder, 'dimensions', settings.OPENAI_EMBEDDING_DIMENSIONS
        ),
    )
