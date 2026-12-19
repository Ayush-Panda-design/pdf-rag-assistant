"""Text cleanup: whitespace, page numbers, and repeated headers or footers."""

import re
from collections import Counter
from collections.abc import Sequence

from app.rag.ports import ExtractedPage

_PAGE_NUMBER = re.compile(r"^(page\s+)?\d+(\s*(of|/)\s*\d+)?$", re.IGNORECASE)
_DIGITS = re.compile(r"\d+")
_SPACES = re.compile(r"[ \t\u00a0]+")


def _normalize(block: str) -> str:
    return _SPACES.sub(" ", block.replace("\x00", "")).strip()


def _signature(block: str) -> str:
    """Page numbers inside a running header ("Policy - page 3") must not defeat repeat detection."""
    return _DIGITS.sub("#", block.lower())


def clean_pages(pages: Sequence[ExtractedPage]) -> list[ExtractedPage]:
    split = [[_normalize(b) for b in page.text.split("\n\n")] for page in pages]
    split = [[b for b in blocks if b and not _PAGE_NUMBER.match(b)] for blocks in split]

    def edges(blocks: list[str]) -> list[str]:
        """Running headers sit first on a page and footers last; body text is never an edge-only
        candidate in the middle."""
        return blocks[:1] + blocks[-1:] if len(blocks) > 1 else []

    repeated: set[str] = set()
    if len(pages) >= 4:
        counts: Counter[str] = Counter()
        for blocks in split:
            counts.update({_signature(b) for b in edges(blocks)})
        threshold = max(3, int(len(pages) * 0.4))
        repeated = {sig for sig, n in counts.items() if n >= threshold and len(sig) <= 120}

    cleaned: list[ExtractedPage] = []
    for page, blocks in zip(pages, split, strict=True):
        edge_blocks = {id(b) for b in edges(blocks)}
        kept = [b for b in blocks if not (id(b) in edge_blocks and _signature(b) in repeated)]
        cleaned.append(ExtractedPage(page.page_number, "\n\n".join(kept)))
    return cleaned
