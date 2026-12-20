"""Section-aware, page-tracking chunker with a context prefix for retrieval."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.ports import Chunk, ExtractedPage

_NUMBERED_HEADING = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?|[IVXLC]+\.|(?:section|article|clause|chapter|part)\s+\w+[.:]?)\s+\S",
    re.IGNORECASE,
)
# "Annexure A. Network hospitals", "Appendix 2", "Schedule III: Fees". The label must be a capital
# letter, number or Roman numeral, so "schedule of fees" in running text does not match.
_ATTACHMENT_HEADING = re.compile(
    r"^(?:annexure|annex|appendix|schedule|exhibit|attachment)[\s-]+"
    r"(?-i:[A-Z]|[IVXLC]+|\d+)(?:[.:)]|\s|$)",
    re.IGNORECASE,
)
# "16 to 30 days ..." and "8 Hours" are amounts in a table or sentence, not numbered headings.
_COUNT = re.compile(r"^\d+\s+(?:[a-z]|(?:Hours?|Hrs?|Days?|Marks?|Credits?)\b)")
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+")


def is_heading(block: str) -> bool:
    if "\n" in block or len(block) > 90 or block.endswith((".", ",")):
        return False
    if block.endswith(":") and len(block.split()) > 5:
        return False  # a sentence that introduces a list, not a heading
    if _COUNT.match(block):
        return False
    if _NUMBERED_HEADING.match(block) or _ATTACHMENT_HEADING.match(block):
        return True
    letters = [c for c in block if c.isalpha()]
    return len(letters) >= 3 and sum(c.isupper() for c in letters) / len(letters) >= 0.8


def _split_long(text: str, size: int) -> list[str]:
    """Break text longer than `size` at sentence ends, then at whitespace if needed."""
    if len(text) <= size:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > 0 else size
            head, sentence = sentence[:cut].strip(), sentence[cut:].strip()
            if current:
                pieces.append(current)
                current = ""
            pieces.append(head)
        if current and len(current) + 1 + len(sentence) > size:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return [p for p in pieces if p]


_MAX_LABEL_SECTIONS = 3


def _section_label(sections: Sequence[str]) -> str | None:
    """Name every section a chunk covers, so a citation never points only at the wrong one."""
    names = list(dict.fromkeys(sections))
    if not names:
        return None
    label = "; ".join(names[:_MAX_LABEL_SECTIONS])
    return f"{label}; ..." if len(names) > _MAX_LABEL_SECTIONS else label


@dataclass
class _Segment:
    text: str
    page: int
    section: str | None
    heading: bool = False
    overlap: bool = False


class SectionChunker:
    def __init__(self, *, chunk_size: int, overlap: int) -> None:
        if overlap >= chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")
        self._size = chunk_size
        self._overlap = overlap

    def chunk(self, pages: Sequence[ExtractedPage], *, title: str) -> list[Chunk]:
        segments = self._segments(pages)
        chunks: list[Chunk] = []
        buffer: list[_Segment] = []

        def length() -> int:
            return sum(len(s.text) for s in buffer) + 2 * max(len(buffer) - 1, 0)

        for segment in segments:
            own = [s for s in buffer if not s.overlap]
            lone_heading = len(own) == 1 and own[0].heading  # keep a heading with its text
            if own and not lone_heading and length() + 2 + len(segment.text) > self._size:
                carried: list[_Segment] = []
                if len(buffer) > 1 and buffer[-1].heading:
                    carried.append(buffer.pop())  # never leave a heading orphaned at the end
                self._emit(chunks, buffer, title)
                buffer = self._overlap_seed(chunks[-1]) + carried if chunks else carried
            buffer.append(segment)
        if any(not s.overlap for s in buffer):
            self._emit(chunks, buffer, title)
        return chunks

    def _segments(self, pages: Sequence[ExtractedPage]) -> list[_Segment]:
        segments: list[_Segment] = []
        section: str | None = None
        for page in pages:
            for block in (b.strip() for b in page.text.split("\n\n")):
                if not block:
                    continue
                if is_heading(block):
                    section = block
                    segments.append(_Segment(block, page.page_number, section, heading=True))
                    continue
                for piece in _split_long(block, self._size):
                    segments.append(_Segment(piece, page.page_number, section))
        return segments

    def _overlap_seed(self, previous: Chunk) -> list[_Segment]:
        if self._overlap == 0:
            return []
        tail = previous.raw_text[-self._overlap :]
        if len(previous.raw_text) > self._overlap and " " in tail:
            tail = tail.split(" ", 1)[1]  # start at a word boundary
        tail = tail.strip()
        if not tail:
            return []
        return [_Segment(tail, previous.page_end, previous.section, overlap=True)]

    @staticmethod
    def _emit(chunks: list[Chunk], buffer: list[_Segment], title: str) -> None:
        own = [s for s in buffer if not s.overlap]
        if not own:
            return
        raw = "\n\n".join(s.text for s in buffer).strip()
        if not raw:
            return
        page_start, page_end = own[0].page, own[-1].page
        section = _section_label([s.section for s in own if s.section])
        prefix = " > ".join(part for part in (title, section, f"p{page_start}") if part)
        chunks.append(
            Chunk(
                chunk_index=len(chunks),
                page_start=page_start,
                page_end=page_end,
                section=section,
                raw_text=raw,
                indexed_text=f"{prefix}\n{raw}",
            )
        )
