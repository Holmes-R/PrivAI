"""Token-budgeted, structure-aware chunking with stable revision-scoped IDs.

The embedding model has a hard input limit (``max_seq_length``). Every chunk is
measured with that model's tokenizer *including* the ``[title]`` prefix that is
prepended before embedding, so no chunk can be silently truncated by the model.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

CHUNK_FORMAT = 2

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Block:
    """An extraction unit that carries the structure of the source document."""

    text: str
    page: int | None = None
    section: str = ""
    kind: str = "text"  # text | heading | table


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    text: str
    page: int | None
    section: str
    kind: str
    ordinal: int
    content_hash: str
    # The exact prefix counted against the embedding budget. Empty means the
    # title was too large for the configured budget and had to be omitted;
    # ``None`` falls back to the caller's title for ad-hoc chunks.
    prefix: str | None = None

    def embedding_text(self, title: str = "") -> str:
        prefix = self.prefix if self.prefix is not None else f"[{title}] "
        return f"{prefix}{self.text}"


def normalize_text(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def token_count(text: str, tokenizer=None) -> int:
    """Count tokens with the embedding tokenizer, with a conservative fallback."""
    if not text:
        return 0
    if tokenizer is not None and hasattr(tokenizer, "encode"):
        try:
            return len(tokenizer.encode(text, add_special_tokens=False))
        except TypeError:
            try:
                return len(tokenizer.encode(text))
            except Exception:  # noqa: BLE001, S110 - fall back to the safe bound
                pass
        except Exception:  # noqa: BLE001, S110 - fall back to the safe bound
            pass
    # Subword tokenizers produce at least as many tokens as words, and roughly
    # one per four characters for long identifiers. Taking the larger bound
    # keeps the fallback safely under the model limit.
    return max(len(text.split()), math.ceil(len(text) / 4))


def _split_units(block: Block) -> list[str]:
    text = block.text.strip()
    if not text:
        return []
    if block.kind == "table":
        return [row.strip() for row in text.splitlines() if row.strip()]
    parts = [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]
    return parts or [text]


def _split_oversized(unit: str, budget: int, tokenizer) -> list[str]:
    """Split a single oversized sentence or table row without dropping text."""
    words = unit.split()
    if not words:
        return []
    pieces: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        if current and token_count(candidate, tokenizer) > budget:
            pieces.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        pieces.append(" ".join(current))
    # A single pathological token still has to fit the model budget.
    safe: list[str] = []
    for piece in pieces:
        if token_count(piece, tokenizer) <= budget:
            safe.append(piece)
            continue
        step = max(1, budget * 3)
        safe.extend(piece[i : i + step] for i in range(0, len(piece), step))
    return safe


def _tail_units(units: list[str], overlap_tokens: int, tokenizer) -> list[str]:
    if overlap_tokens <= 0:
        return []
    tail: list[str] = []
    used = 0
    for unit in reversed(units):
        size = token_count(unit, tokenizer)
        if tail and used + size > overlap_tokens:
            break
        tail.insert(0, unit)
        used += size
    return tail


def _prefix(title: str, max_tokens: int, tokenizer) -> tuple[str, int]:
    prefix = f"[{title}] "
    size = token_count(prefix, tokenizer)
    if size < max_tokens:
        return prefix, max_tokens - size
    # Never let a pathological title consume the whole evidence budget.
    short = f"[{title[:40]}] "
    short_size = token_count(short, tokenizer)
    if short_size < max_tokens:
        return short, max_tokens - short_size
    return "", max_tokens


def chunk_blocks(
    blocks: list[Block],
    *,
    document_id: int,
    revision: int,
    title: str,
    tokenizer=None,
    max_tokens: int = 256,
    overlap_tokens: int = 32,
) -> list[Chunk]:
    """Chunk blocks without exceeding the embedding budget for prefix + text."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    prefix, budget = _prefix(title, max_tokens, tokenizer)

    chunks: list[Chunk] = []
    current: list[str] = []
    current_tokens = 0
    page: int | None = None
    section = ""
    kind = "text"
    ordinal = 0

    def emit(carry: bool) -> None:
        nonlocal current, current_tokens, ordinal
        if not current:
            return
        text = "\n".join(current).strip()
        if not text:
            current, current_tokens = [], 0
            return
        digest = hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()
        if revision == 0:
            chunk_id = f"doc{document_id}_c{ordinal}"
        else:
            chunk_id = f"d{document_id}:r{revision}:c{ordinal:04d}:{digest[:10]}"
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                text=text,
                page=page,
                section=section,
                kind=kind,
                ordinal=ordinal,
                content_hash=digest,
                prefix=prefix,
            )
        )
        ordinal += 1
        current = _tail_units(current, overlap_tokens, tokenizer) if carry else []
        current_tokens = sum(token_count(unit, tokenizer) for unit in current)

    heading_prefix = ""
    for block in blocks:
        if block.kind == "heading":
            # Headings set the section and become searchable text on the next
            # content block. A heading-only chunk tends to outrank the evidence.
            if current and block.section != section:
                emit(carry=False)
            page, section = block.page, block.section
            heading_prefix = (
                f"{heading_prefix}\n{block.text}".strip()
                if heading_prefix
                else block.text
            )
            continue
        if heading_prefix:
            block = Block(
                text=f"{heading_prefix}\n{block.text}",
                page=block.page,
                section=block.section,
                kind=block.kind,
            )
            heading_prefix = ""
        if current and (block.page != page or block.section != section):
            emit(carry=False)
        page, section = block.page, block.section
        for unit in _split_units(block):
            kind = block.kind
            pieces = (
                _split_oversized(unit, budget, tokenizer)
                if token_count(unit, tokenizer) > budget
                else [unit]
            )
            for piece in pieces:
                size = token_count(piece, tokenizer)
                if current and current_tokens + size > budget:
                    emit(carry=True)
                # Carry-over overlap can itself fill the budget; drop it first.
                if current and current_tokens + size > budget:
                    current, current_tokens = [], 0
                current.append(piece)
                current_tokens += size
    emit(carry=False)
    return chunks
