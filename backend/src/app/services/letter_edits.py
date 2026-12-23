"""An officer's own changes to a finished letter, typed on the screen: which parts of it are still
as they were drafted. Pure, no database and no model.

A statement keeps the page it came from only while its wording is untouched. Everything else is
marked as the officer's own words, so that nothing typed by hand looks like it is in the book."""

import re
from collections.abc import Sequence
from itertools import groupby

from app.rag.letters import needs_space
from app.schemas.chat import LetterSegmentView

_WORD = re.compile(r"\w+|[^\w\s]")


def mark_changes(text: str, drafted: Sequence[LetterSegmentView]) -> list[LetterSegmentView]:
    """`text` cut into parts again. Line breaks and spaces may change without losing a mark.
    Standard wording is compared line by line, but a statement from the document only as a whole:
    a line taken out of it can change what it says."""
    words = list(_WORD.finditer(text))
    pieces = [
        (index, piece)
        for index, segment in enumerate(drafted)
        for piece in (segment.text.splitlines() if segment.tag == "FORMAL" else [segment.text])
    ]
    kept = _kept([[m.group() for m in _WORD.finditer(piece)] for _, piece in pieces], words)

    def source(index: int) -> int | None:
        piece = kept[index]
        part = None if piece is None else pieces[piece][0]
        return None if part is None or drafted[part].tag == "USER" else part

    out: list[LetterSegmentView] = []
    runs = [(part, next(group)) for part, group in groupby(range(len(words)), key=source)]
    for i, (part, first) in enumerate(runs):
        start = words[first].start() if i else 0
        end = words[runs[i + 1][1]].start() if i + 1 < len(runs) else len(text)
        segment = _own(text[start:end])
        if part is not None:
            segment = drafted[part].model_copy(update={"text": text[start:end]})
        # Words typed against a drafted part ("and/or") are read as one with it, so are theirs too.
        while out and (
            out[-1].tag == segment.tag == "USER" or needs_space(out[-1].text, segment.text)
        ):
            segment = _own(out.pop().text + segment.text)
        out.append(segment)
    return out


def own_words(letter: Sequence[LetterSegmentView]) -> str:
    return "\n".join(s.text.strip() for s in letter if s.tag == "USER")


def _own(text: str) -> LetterSegmentView:
    return LetterSegmentView(tag="USER", text=text, citations=[])


def _kept(parts: Sequence[Sequence[str]], words: Sequence[re.Match[str]]) -> list[int | None]:
    """For every word of the letter, the drafted part it still belongs to. The longest part found
    whole is settled first and the others are looked for on its two sides, so that a short part
    ("and") is never taken for the same word elsewhere."""
    joined = " "
    starts: list[int] = []  # where the space before each word is; last, the one after them all
    for word in words:
        starts.append(len(joined) - 1)
        joined += word.group() + " "
    starts.append(len(joined) - 1)
    index_at = {start: index for index, start in enumerate(starts)}

    kept: list[int | None] = [None] * len(words)
    todo = [(0, len(parts), 0, len(words))]
    while todo:
        first, last, start, end = todo.pop()
        for part in sorted(range(first, last), key=lambda p: -len(parts[p])):
            if not parts[part]:
                continue
            wanted = f" {' '.join(parts[part])} "
            found = joined.find(wanted, starts[start], starts[end] + 1)
            if found < 0:
                continue
            begins = index_at[found]
            ends = begins + len(parts[part])
            kept[begins:ends] = [part] * (ends - begins)
            todo += [(first, part, start, begins), (part + 1, last, ends, end)]
            break
    return kept
