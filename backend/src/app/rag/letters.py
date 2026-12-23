"""Grounding rules for drafted letters.

A letter is a list of segments, each tagged by where its content comes from:
  DOC    a fact or rule taken from the document; must cite sources that were actually provided
  USER   a detail the user typed (name, date, reason); must not contain numbers the user never typed
  FORMAL salutation, closing or connective wording; must carry no facts, so no digits at all

The model proposes the tags, but code enforces what each tag allows, so a model that mislabels or
invents content is caught instead of trusted.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.rag.citations import resolve_citations
from app.rag.context import ContextItem

Tag = Literal["DOC", "USER", "FORMAL"]
Status = Literal["ready", "needs_info", "refused"]
Reason = Literal[
    "ok",
    "not_in_document",
    "needs_info_without_questions",
    "empty_letter",
    "ungrounded_doc_segment",
    "no_document_basis",
    "formal_contains_facts",
    "invented_user_detail",
    "placeholder_text",
    "garbled_text",
]

MAX_QUESTIONS = 5
MAX_ISSUES = 4
_DIGITS = re.compile(r"\d+")
_LATIN_LIMIT = 0x24F  # Latin letters, including accents, end here; Cyrillic, Devanagari etc. follow
# What the model writes when it has nothing real to put: "[Name]", "Date: Today", or the user's
# own "Today is ..." copied into the letter instead of being used as its date.
_PLACEHOLDER = re.compile(
    r"\[[^\]\n]{1,40}\]|\btoday(?:'s date)? is\b|\bdate:\s*(?:today|tomorrow)\b|\bon tomorrow\b",
    re.IGNORECASE,
)


# Where a new block of a letter begins. If the model forgot the line break before one of these,
# the check adds it, so the sender's details, the date, the recipient and the subject never run
# together on one line.
_BLOCK_START = re.compile(
    r"^(?:(?i:to[,:]|to the (?!best\b)[^.\n]{1,40},|subject:)|[A-Z]{3,}:\s"
    r"|(?:[A-Z][a-z]+day, )?\d{1,2} [A-Z][a-z]+ \d{4}\s*$"
    r"|\u0938\u0947\u0935\u093e \u092e\u0947\u0902)"
)
_PARAGRAPH_START = re.compile(
    r"^(?:dear\b|respected\b|(?:sir|madam|sir/madam),\s*$|"
    r"yours\b|sincerely\b|regards\b|with regards\b|"
    r"\u0906\u0926\u0930\u0923\u0940\u092f|\u092d\u0935\u0926\u0940\u092f)",
    re.IGNORECASE,
)
# Lines that nothing may follow on the same line.
_SALUTATION = re.compile(
    r"^(?:(?:dear|respected)\b[^.\n]{0,60}|sir|madam|sir/madam),\s*$", re.IGNORECASE
)
# The salutation written into the subject line.
_AFTER_SUBJECT = re.compile(
    r"^(subject:[^\n]*?)\s+((?:(?:dear|respected) )?(?:sir|madam|sir/madam),)\s*$", re.IGNORECASE
)
_WEEKDAY = re.compile(r"\b[A-Z][a-z]+day, (?=\d{1,2} [A-Z][a-z]+ \d{4}\s*$)", re.MULTILINE)
_PARAGRAPH_CHARS = 40  # shorter pieces are lines of an address or a signature
_DATE_OR_CLOSING = re.compile(
    r"^(?:(?:date:\s*)?\d{1,2} [a-z]+ \d{4}"
    r"|(?:yours\b|sincerely\b|regards\b|with regards\b|thanking you\b)[^.\n]{0,30},)\s*$",
    re.IGNORECASE,
)


def _garbled(text: str) -> bool:
    """True when one word mixes Latin letters with letters of another alphabet ("toйна")."""
    for word in re.findall(r"\w+", text):
        latin = any(c.isascii() and c.isalpha() for c in word)
        other = any(c.isalpha() and ord(c) > _LATIN_LIMIT for c in word)
        if latin and other:
            return True
    return False


def _sources_stating(numbers: set[str], context: Sequence[ContextItem]) -> list[ContextItem] | None:
    """The sources that contain every one of these numbers, or None if any is in no source."""
    found: list[ContextItem] = []
    for number in sorted(numbers):
        holders = [i for i in context if number in set(_DIGITS.findall(i.chunk.raw_text))]
        if not holders:
            return None
        for holder in holders[:1]:
            if holder not in found:
                found.append(holder)
    return found


def _with_block_breaks(segments: list["GroundedSegment"]) -> list["GroundedSegment"]:
    fixed: list[GroundedSegment] = []
    for segment in segments:
        text = _AFTER_SUBJECT.sub(r"\1\n\n\2", segment.text)
        if not segment.sources:  # a letter is dated without the day of the week
            text = _WEEKDAY.sub("", text)
        if fixed and not fixed[-1].text.endswith("\n") and not text.startswith("\n"):
            line_before = fixed[-1].text.rsplit("\n", 1)[-1]
            if _PARAGRAPH_START.match(text) or _SALUTATION.match(line_before):
                text = "\n\n" + text
            elif _BLOCK_START.match(text) or _DATE_OR_CLOSING.match(line_before):
                text = "\n" + text
        fixed.append(GroundedSegment(segment.tag, text, segment.sources))
    return fixed


class SegmentLike(Protocol):
    """Read-only members, so any object with these fields (such as a pydantic model) fits."""

    @property
    def tag(self) -> Tag: ...

    @property
    def text(self) -> str: ...

    @property
    def citations(self) -> Sequence[str]: ...

    @property
    def starts_paragraph(self) -> bool: ...


class LetterLike(Protocol):
    @property
    def status(self) -> Literal["needs_info", "ready", "not_in_document"]: ...

    @property
    def questions(self) -> Sequence[str]: ...

    @property
    def question_sources(self) -> Sequence[str]: ...

    @property
    def issues(self) -> Sequence[str]: ...

    @property
    def segments(self) -> Sequence[SegmentLike]: ...


@dataclass(frozen=True)
class GroundedSegment:
    tag: Tag
    text: str
    sources: list[ContextItem] = field(default_factory=list)  # DOC segments only


@dataclass(frozen=True)
class LetterCheck:
    status: Status
    reason: Reason
    questions: list[str] = field(default_factory=list)
    asked_from: list[ContextItem] = field(default_factory=list)  # the rules behind the questions
    segments: list[GroundedSegment] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)  # problems to tell the user about


def _refused(reason: Reason, unknown: list[str] | None = None) -> LetterCheck:
    return LetterCheck(status="refused", reason=reason, unknown_ids=unknown or [])


def check_letter(output: LetterLike, context: Sequence[ContextItem], user_text: str) -> LetterCheck:
    """Validate a model's letter reply. `user_text` is everything the user typed for this letter."""
    if output.status == "not_in_document":
        return _refused("not_in_document")

    if output.status == "needs_info":
        questions = [q.strip() for q in output.questions if q.strip()][:MAX_QUESTIONS]
        if not questions:
            return _refused("needs_info_without_questions")
        asked_from, _ = resolve_citations(output.question_sources, context)
        return LetterCheck(
            status="needs_info", reason="ok", questions=questions, asked_from=asked_from
        )

    user_numbers = set(_DIGITS.findall(user_text))
    segments: list[GroundedSegment] = []
    unknown: list[str] = []
    for raw in output.segments:
        text = raw.text.strip(" \t")  # keep newlines: they are the letter's line breaks
        if not text.strip():
            continue
        if raw.starts_paragraph and segments and len(text) >= _PARAGRAPH_CHARS:
            text = "\n\n" + text.lstrip("\n")
        if raw.tag == "DOC":
            sources, missing = resolve_citations(raw.citations, context)
            unknown += missing
            if not sources:
                return _refused("ungrounded_doc_segment", unknown)
            segments.append(GroundedSegment("DOC", text, sources))
        elif _PLACEHOLDER.search(text):
            return _refused("placeholder_text", unknown)
        elif _garbled(text):
            return _refused("garbled_text", unknown)
        elif raw.tag == "FORMAL":
            numbers = set(_DIGITS.findall(text))
            if not numbers:
                segments.append(GroundedSegment("FORMAL", text))
            elif numbers <= user_numbers:
                # Only the label is wrong: every number is the user's own, which is exactly the
                # test a USER segment must pass. Typical case: "Subject: ... course code CS201".
                segments.append(GroundedSegment("USER", text))
            else:
                return _refused("formal_contains_facts", unknown)
        else:
            extra = set(_DIGITS.findall(text)) - user_numbers
            if not extra:
                segments.append(GroundedSegment("USER", text))
            elif all(len(n) >= 2 for n in extra) and (held := _sources_stating(extra, context)):
                # A figure or date the user never typed but a source states: the label is wrong,
                # not the fact. Treat it as a document fact and cite the source it came from.
                segments.append(GroundedSegment("DOC", text, held))
            else:
                return _refused("invented_user_detail", unknown)

    if not segments:
        return _refused("empty_letter", unknown)
    if not any(s.tag == "DOC" for s in segments):
        return _refused("no_document_basis", unknown)
    issues = [" ".join(i.split()) for i in output.issues if i.strip()][:MAX_ISSUES]
    return LetterCheck(
        status="ready",
        reason="ok",
        segments=_with_block_breaks(segments),
        unknown_ids=unknown,
        issues=issues,
    )


_NO_SPACE_BEFORE = ".,;:!?)%\u201d\u2019"
_NO_SPACE_AFTER = "(\u201c\u2018"


def needs_space(previous: str, following: str) -> bool:
    """Segments join with a space, except at a line break or before closing punctuation."""
    if not previous or not following:
        return False
    if previous.endswith(("\n", " ")) or following.startswith(("\n", " ")):
        return False
    return following[0] not in _NO_SPACE_BEFORE and previous[-1] not in _NO_SPACE_AFTER


def render_letter(segments: Sequence[GroundedSegment]) -> str:
    """Join segments into plain text. Segments carry their own line breaks; otherwise a space."""
    parts: list[str] = []
    for segment in segments:
        if parts and needs_space(parts[-1], segment.text):
            parts.append(" ")
        parts.append(segment.text)
    return "".join(parts)
