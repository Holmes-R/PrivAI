"""Token-aware chunking with source locations.

Chunking is deterministic: the same text, page map and settings always produce
the same chunk boundaries, offsets and ids. No model tokenizer is required at
chunk time; the estimate is deliberately conservative and the configured budget
is small enough that the embedding model's hard context limit is never the
limiting factor.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

WORD_RE = re.compile(r'\S+')
HEADING_RE = re.compile(r'^(#{1,6})\s+(.+?)\s*$', re.MULTILINE)
SENTENCE_END = ('.', '!', '?', ':', ';')


def estimate_tokens(text: str) -> int:
    """Estimate tokens for a mixed technical text.

    OpenAI's tokenizer averages roughly four characters per token for English.
    Counting words and charging longer identifiers proportionally is safer for
    logs, stack traces and version strings than a plain ``len(text) // 4``.
    """
    if not text:
        return 0
    return sum(max(1, math.ceil(len(word) / 4)) for word in WORD_RE.findall(text))


@dataclass
class Chunk:
    index: int
    text: str
    start_offset: int
    end_offset: int
    page_number: int | None = None
    section_title: str | None = None
    metadata: dict = field(default_factory=dict)


def _page_map(pages: list[dict] | None) -> list[tuple[int, int, int]]:
    """Return ``(offset, end_offset, page_number)`` for each extracted page."""
    if not pages:
        return []
    result = []
    offset = 0
    for page in pages:
        text = page.get('text') or ''
        result.append((offset, offset + len(text), int(page.get('page') or 0)))
        offset += len(text) + 2  # separator used below
    return result


def _page_for(offset: int, mapping: list[tuple[int, int, int]]) -> int | None:
    for start, end, page in mapping:
        if start <= offset < end:
            return page or None
    if mapping:
        return mapping[-1][2] or None
    return None


def _heading_for(offset: int, headings: list[tuple[int, str]]) -> str | None:
    title = None
    for position, text in headings:
        if position > offset:
            break
        title = text
    return title


def chunk_text(
    text: str,
    *,
    max_tokens: int = 400,
    overlap_tokens: int = 60,
    pages: list[dict] | None = None,
) -> list[Chunk]:
    """Split text into overlapping chunks bounded by an estimated token budget."""
    if not text or not text.strip():
        return []
    max_tokens = max(32, int(max_tokens))
    overlap_tokens = max(0, min(int(overlap_tokens), max_tokens // 2))

    page_mapping = _page_map(pages)
    headings = [
        (match.start(), match.group(2).strip())
        for match in HEADING_RE.finditer(text)
    ]

    words = [
        (match.start(), match.end(), max(1, math.ceil(len(match.group()) / 4)))
        for match in WORD_RE.finditer(text)
    ]
    chunks: list[Chunk] = []
    cursor = 0
    index = 0
    while cursor < len(words):
        token_total = 0
        end_cursor = cursor
        while end_cursor < len(words) and token_total < max_tokens:
            token_total += words[end_cursor][2]
            end_cursor += 1
        if end_cursor == cursor:
            break

        # Prefer to end at a sentence boundary near the budget unless this is
        # the final chunk or the boundary would discard most of the budget.
        if end_cursor < len(words):
            boundary = None
            for candidate in range(end_cursor - 1, cursor, -1):
                word = words[candidate][0:2]
                segment = text[word[0]:word[1]]
                if segment.endswith(SENTENCE_END):
                    used = sum(item[2] for item in words[cursor:candidate + 1])
                    if used >= max_tokens * 0.55:
                        boundary = candidate + 1
                        break
            if boundary:
                end_cursor = boundary

        start = words[cursor][0]
        end = words[end_cursor - 1][1]
        raw = text[start:end]
        stripped = raw.strip()
        if stripped:
            trim_start = start + (len(raw) - len(raw.lstrip()))
            trim_end = end - (len(raw) - len(raw.rstrip()))
            chunks.append(
                Chunk(
                    index=index,
                    text=stripped,
                    start_offset=trim_start,
                    end_offset=trim_end,
                    page_number=_page_for(trim_start, page_mapping),
                    section_title=_heading_for(trim_start, headings),
                    metadata={
                        'token_estimate': estimate_tokens(stripped),
                        'word_count': len(WORD_RE.findall(stripped)),
                    },
                )
            )
            index += 1

        if end_cursor >= len(words):
            break

        # Step back for overlap, but always make forward progress.
        overlap_count = 0
        overlap_total = 0
        back = end_cursor - 1
        while back > cursor and overlap_total < overlap_tokens:
            overlap_total += words[back][2]
            overlap_count += 1
            back -= 1
        cursor = max(cursor + 1, end_cursor - overlap_count)
    return chunks
