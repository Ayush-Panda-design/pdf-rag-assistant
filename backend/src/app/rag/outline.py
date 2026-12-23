"""A manual is many laws in one book. Its outline says where each one starts, so that every passage
carries the name of the law it belongs to and no passage mixes two laws."""

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from app.rag.ports import Chunk, Chunker, ExtractedPage


class OutlineMismatch(ValueError):
    pass


@dataclass(frozen=True)
class Part:
    page: int
    starts: str  # the first words of the part on that page; empty when it starts the page
    title: str  # empty for pages that hold no rules (contents, advertisements): not searched


def read_outline(path: Path) -> list[Part]:
    return [Part(**row) for row in json.loads(path.read_text(encoding="utf-8"))]


def split_by_outline(
    pages: Sequence[ExtractedPage], outline: Sequence[Part]
) -> list[tuple[Part, list[ExtractedPage]]]:
    """Cut the pages where each part starts. Raises OutlineMismatch rather than give a passage the
    name of another law."""
    text = {page.page_number: page.text for page in pages}
    starts: list[tuple[int, int]] = []
    for part in outline:
        at = text.get(part.page, "").find(part.starts) if part.page in text else -1
        if at < 0:
            raise OutlineMismatch(f"page {part.page} has no text {part.starts!r} ({part.title})")
        starts.append((part.page, at))
    if starts != sorted(set(starts)) or not starts or starts[0] != (pages[0].page_number, 0):
        raise OutlineMismatch("the parts must be in order, from the start of the book")

    result = []
    for index, part in enumerate(outline):
        (first, begin) = starts[index]
        (last, end) = starts[index + 1] if index + 1 < len(starts) else (len(text) + 1, 0)
        own = []
        for page in pages:
            if not first <= page.page_number <= last:
                continue
            stop = end if page.page_number == last else None
            start = begin if page.page_number == first else 0
            own.append(ExtractedPage(page.page_number, page.text[start:stop].strip()))
        result.append((part, own))
    return result


def chunk_by_outline(
    chunker: Chunker, pages: Sequence[ExtractedPage], outline: Sequence[Part]
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for part, own in split_by_outline(pages, outline):
        if not part.title:
            continue
        for chunk in chunker.chunk(own, title=part.title):
            chunks.append(replace(chunk, chunk_index=len(chunks), section=part.title))
    return chunks
