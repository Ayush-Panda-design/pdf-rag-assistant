"""Reading order for scanned books. A scan often holds two facing pages side by side, and some
pages are scanned upside down. Read straight across, the left and right pages mix line by line and
rules are cut in half; so each side is read on its own, from top to bottom."""

import re
import statistics
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import pairwise
from typing import Any


@dataclass(frozen=True)
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def middle(self) -> float:
        return (self.y0 + self.y1) / 2


# A document counts as a scanned book when this share of its pages has a clean gap in the middle.
_BOOK_SHARE = 0.5
# The gap is looked for between these parts of the width.
_GAP_FROM, _GAP_TO = 40, 60
_MIN_LINES_PER_SIDE = 3
# Lines of running text fill most of their side; the cells of a table do not.
_PROSE_WIDTH = 0.45

# "(a)", "(2)", "31.", "6-A.", a bullet: a line that begins like this begins a new paragraph.
_MARKER = re.compile(
    r"^\W{0,3}(?:[(\[]\s?\w{1,4}\s?[)\]]|\d{1,3}(?:-?[A-Z]{1,2})?\s?[.)]\s|[\u2022\u25cf]|NOTE\b)"
)


def _lines(page: Any) -> list[Line]:
    """The page's lines, turned the right way up if the page was scanned upside down."""
    directions: Counter[bool] = Counter()
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            directions[line["dir"][0] < -0.9] += sum(len(s["text"]) for s in line["spans"])
    turned = directions[True] > directions[False]
    width, height = page.rect.width, page.rect.height
    grouped: dict[tuple[int, int], list[Line]] = {}
    for x0, y0, x1, y1, text, block, line, _ in page.get_text("words"):
        if turned:
            x0, y0, x1, y1 = width - x1, height - y1, width - x0, height - y0
        grouped.setdefault((block, line), []).append(Line(x0, y0, x1, y1, text))
    return [_join(words) for words in grouped.values()]


def _join(words: Sequence[Line]) -> Line:
    words = sorted(words, key=lambda w: w.x0)
    return Line(
        words[0].x0,
        min(w.y0 for w in words),
        max(w.x1 for w in words),
        max(w.y1 for w in words),
        " ".join(w.text for w in words),
    )


def _gap(lines: Sequence[Line], width: float) -> float | None:
    """Where the two facing pages meet, or None if this is one page."""
    crossings = {
        percent: sum(line.x0 < width * percent / 100 < line.x1 for line in lines)
        for percent in range(_GAP_FROM, _GAP_TO + 1)
    }
    # The clearest place, and among equals the one nearest the middle.
    best = min(crossings, key=lambda percent: (crossings[percent], abs(percent - 50)))
    if crossings[best] > max(1, len(lines) // 50):
        return None
    return width * best / 100


def _is_prose(lines: Sequence[Line], width: float) -> bool:
    words = [line for line in lines if len(line.text) > 3]
    if len(words) < _MIN_LINES_PER_SIDE:
        return False
    return statistics.median(line.x1 - line.x0 for line in words) >= width * _PROSE_WIDTH


def _rows(lines: Sequence[Line]) -> list[Line]:
    """Pieces of one printed line (a number and its text) put back together, top to bottom."""
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda item: item.middle):
        if not any(c.isalnum() for c in line.text):
            continue  # specks read as punctuation
        last = rows[-1] if rows else []
        level = bool(last) and abs(line.middle - last[0].middle) < 0.4 * (line.y1 - line.y0)
        # On a page scanned at an angle, two printed lines can be level but never side by side.
        beside = all(line.x0 > other.x1 - 3 or line.x1 < other.x0 + 3 for other in last)
        if level and beside:
            last.append(line)
        else:
            rows.append([line])
    return [_join(row) for row in rows]


def _paragraphs(rows: Sequence[Line]) -> str:
    if not rows:
        return ""
    steps = [below.middle - above.middle for above, below in pairwise(rows)]
    pitch = statistics.median(steps) if steps else 0.0
    left, right = min(r.x0 for r in rows), max(r.x1 for r in rows)
    paragraphs = [rows[0].text]
    for above, row in pairwise(rows):
        ended_short = above.x1 < right - 0.15 * (right - left)
        if ended_short or _MARKER.match(row.text) or row.middle - above.middle > 1.6 * pitch:
            paragraphs.append(row.text)
        elif paragraphs[-1].endswith("-") and row.text[:1].islower():
            paragraphs[-1] = paragraphs[-1][:-1] + row.text
        else:
            paragraphs[-1] += f" {row.text}"
    return "\n\n".join(paragraphs)


def _letters(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalpha())


def _running_header(sides: Sequence[Sequence[Line]]) -> str | None:
    """The book's title when it is printed at the top of many pages. It says nothing about the
    page, and in capitals it would pass for a section heading."""
    tops = Counter(_letters(rows[0].text) for rows in sides if rows)
    common = tops.most_common(1)
    if not common or common[0][1] < max(3, len(sides) // 20) or len(common[0][0]) < 5:
        return None
    return common[0][0]


def _without_header(rows: list[Line], header: str | None) -> list[Line]:
    if not rows or header is None:
        return rows
    # A scan spells the same title in many ways, and a section number may stand beside it.
    top = _letters(rows[0].text)
    alike = SequenceMatcher(None, header, top, autojunk=False).ratio() > 0.75
    return rows[1:] if alike or header in top else rows


def read_facing_pages(document: Any) -> list[str | None] | None:
    """The text of a scanned book, one entry for each PDF page: the left page, then the right one.
    A page that is not two facing pages is None, and so is a document that is not such a book."""
    found: list[tuple[list[Line], list[Line]] | None] = []
    prose = 0
    for page in document:
        width = page.rect.width
        lines = _lines(page) if width > page.rect.height else []
        gap = _gap(lines, width) if lines else None
        if gap is None:
            found.append(None)
            continue
        left, right = _split(lines, gap)
        prose += _is_prose(left, gap) and _is_prose(right, width - gap)
        found.append((_rows(left), _rows(right)))
    if prose <= _BOOK_SHARE * len(found):
        return None
    header = _running_header([rows for sides in found if sides for rows in sides])
    return [
        "\n\n".join(filter(None, (_paragraphs(_without_header(rows, header)) for rows in sides)))
        if sides
        else None
        for sides in found
    ]


def _split(lines: Sequence[Line], gap: float) -> tuple[list[Line], list[Line]]:
    left = [line for line in lines if (line.x0 + line.x1) / 2 < gap]
    right = [line for line in lines if (line.x0 + line.x1) / 2 >= gap]
    return left, right
