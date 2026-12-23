"""Packs retrieved chunks into a token budget for the prompt. Never cuts a chunk in half."""

from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.ports import RetrievedChunk

# Rough English estimate (~4 characters per token). The budget is a safety margin, not a meter.
_CHARS_PER_TOKEN = 4
_BLOCK_OVERHEAD_TOKENS = 24  # tags and page attributes around each chunk


@dataclass(frozen=True)
class ContextItem:
    source_id: str  # short id shown to the model, e.g. "S1"; mapped back to the chunk in code
    chunk: RetrievedChunk
    book: str | None = None  # the built-in rule book it is from, when not the open document


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


def _fit(chunks: Sequence[RetrievedChunk], max_tokens: int) -> list[RetrievedChunk]:
    """Keep chunks in the given order while they fit. A chunk that does not fit is skipped whole,
    so a smaller, lower-priority chunk can still use the remaining budget."""
    kept: list[RetrievedChunk] = []
    used = 0
    for chunk in chunks:
        cost = estimate_tokens(chunk.raw_text) + _BLOCK_OVERHEAD_TOKENS
        if used + cost > max_tokens:
            continue
        used += cost
        kept.append(chunk)
    return kept


def build_context(chunks: Sequence[RetrievedChunk], *, max_tokens: int) -> list[ContextItem]:
    """Ranked chunks that fit the budget, numbered S1, S2, ... in ranked order."""
    return [
        ContextItem(source_id=f"S{n}", chunk=chunk)
        for n, chunk in enumerate(_fit(chunks, max_tokens), start=1)
    ]


def neighbour_indices(hits: Sequence[RetrievedChunk], *, expand_top: int, window: int) -> list[int]:
    """Positions of the chunks right before and after the best hits, excluding the hits.

    A syllabus, a policy section or a list is usually split over several consecutive chunks, and
    search finds only some of them. Reading the text around the best hits recovers the rest.
    """
    if window <= 0 or expand_top <= 0:
        return []
    known = {c.chunk_index for c in hits if c.chunk_index is not None}
    wanted: set[int] = set()
    for hit in hits[:expand_top]:
        if hit.chunk_index is None:
            continue
        for offset in range(1, window + 1):
            wanted.update((hit.chunk_index - offset, hit.chunk_index + offset))
    return sorted(i for i in wanted - known if i >= 0)


def build_expanded_context(
    hits: Sequence[RetrievedChunk],
    neighbours: Sequence[RetrievedChunk],
    *,
    max_tokens: int,
) -> list[ContextItem]:
    """Hits first (they claim the budget first), then neighbours fill what is left.

    The chunks that made it are then put back in document order and numbered S1, S2, ... so the
    model reads a list or syllabus in the order it was written.
    """
    kept = _fit([*hits, *neighbours], max_tokens)
    unique = {c.chunk_id: c for c in kept}.values()
    ordered = sorted(unique, key=lambda c: (c.chunk_index is None, c.chunk_index or 0))
    return [ContextItem(source_id=f"S{n}", chunk=chunk) for n, chunk in enumerate(ordered, start=1)]
