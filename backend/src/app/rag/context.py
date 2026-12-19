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


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // _CHARS_PER_TOKEN)


def build_context(chunks: Sequence[RetrievedChunk], *, max_tokens: int) -> list[ContextItem]:
    """Keep chunks in ranked order while they fit. A chunk that does not fit is skipped whole,
    so a smaller, lower-ranked chunk can still use the remaining budget."""
    items: list[ContextItem] = []
    used = 0
    for chunk in chunks:
        cost = estimate_tokens(chunk.raw_text) + _BLOCK_OVERHEAD_TOKENS
        if used + cost > max_tokens:
            continue
        used += cost
        items.append(ContextItem(source_id=f"S{len(items) + 1}", chunk=chunk))
    return items
