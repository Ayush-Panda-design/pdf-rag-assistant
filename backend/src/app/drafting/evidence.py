"""Checks that a fact proposed by the model is really stated in the source document."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

_QUOTES = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
        "\u00ad": "",
    }
)
_SPACE = re.compile(r"\s+")
_BROKEN_WORD = re.compile(r"(\w)- +(\w)")  # a word hyphenated across a line break

_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{4}|\d{2})(?!\d)")
_DAY_MONTH = re.compile(
    r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?(?:\s+day\s+of)?\s+([a-z]{3,9})\.?,?\s+(\d{4})(?!\d)"
)
_MONTH_DAY = re.compile(r"\b([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)")


def normalise(text: str) -> str:
    """For comparison only: Unicode-normalised, curly quotes and dashes made plain, a word broken
    across lines rejoined, whitespace collapsed, case folded."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    text = _SPACE.sub(" ", text)
    return _BROKEN_WORD.sub(r"\1\2", text).strip().casefold()


def tidy(text: str) -> str:
    """For display: the source's own words with line breaks and runs of spaces made single."""
    return _SPACE.sub(" ", unicodedata.normalize("NFC", text)).strip()


@dataclass(frozen=True)
class PageText:
    number: int  # 1-based PDF page
    text: str


def find_quote(quote: str, pages: Sequence[PageText], hint: int | None) -> int | None:
    """The page that contains `quote` (the hinted page first), or None if no page does."""
    wanted = normalise(quote)
    if len(wanted) < 4:
        return None
    ordered = sorted(pages, key=lambda p: (p.number != hint, p.number))
    for page in ordered:
        if wanted in normalise(page.text):
            return page.number
    return None


def _valid(day: int, month: int, year: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def dates_in(text: str) -> list[date]:
    """Every date written in `text` as 22.11.2023, 22/11/23, 22nd November, 2023 or
    November 22, 2023. Day-first, as Indian court orders write them."""
    folded = normalise(text)
    found: list[date] = []
    for day, month, year in _NUMERIC_DATE.findall(folded):
        y = int(year) + (2000 if len(year) == 2 else 0)
        if (d := _valid(int(day), int(month), y)) is not None:
            found.append(d)
    for day, month, year in _DAY_MONTH.findall(folded):
        if month in _MONTHS and (d := _valid(int(day), _MONTHS[month], int(year))):
            found.append(d)
    for month, day, year in _MONTH_DAY.findall(folded):
        if month in _MONTHS and (d := _valid(int(day), _MONTHS[month], int(year))):
            found.append(d)
    return found


def parse_date(value: str) -> date | None:
    """A date as the app stores it: DD.MM.YYYY."""
    match = re.fullmatch(r"\s*(\d{1,2})[./-](\d{1,2})[./-](\d{4})\s*", value)
    return _valid(int(match[1]), int(match[2]), int(match[3])) if match else None


def format_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def number_in(value: str, text: str) -> bool:
    """`value` appears in `text` as a whole number, not inside a longer one."""
    digits = value.strip()
    return bool(digits) and re.search(rf"(?<!\d){re.escape(digits)}(?!\d)", text) is not None


def words_in(value: str, text: str) -> bool:
    """Every word of `value` appears in `text` (for names, which orders spell with initials,
    titles or extra spaces)."""
    words = re.findall(r"\w+", normalise(value))
    haystack = set(re.findall(r"\w+", normalise(text)))
    return bool(words) and all(word in haystack for word in words)
