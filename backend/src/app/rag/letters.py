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
]

MAX_QUESTIONS = 5
_DIGITS = re.compile(r"\d+")


class SegmentLike(Protocol):
    """Read-only members, so any object with these fields (such as a pydantic model) fits."""

    @property
    def tag(self) -> Tag: ...

    @property
    def text(self) -> str: ...

    @property
    def citations(self) -> Sequence[str]: ...


class LetterLike(Protocol):
    @property
    def status(self) -> Literal["needs_info", "ready", "not_in_document"]: ...

    @property
    def questions(self) -> Sequence[str]: ...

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
    segments: list[GroundedSegment] = field(default_factory=list)
    unknown_ids: list[str] = field(default_factory=list)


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
        return LetterCheck(status="needs_info", reason="ok", questions=questions)

    user_numbers = set(_DIGITS.findall(user_text))
    segments: list[GroundedSegment] = []
    unknown: list[str] = []
    for raw in output.segments:
        text = raw.text.strip(" \t")  # keep newlines: they are the letter's line breaks
        if not text.strip():
            continue
        if raw.tag == "DOC":
            sources, missing = resolve_citations(raw.citations, context)
            unknown += missing
            if not sources:
                return _refused("ungrounded_doc_segment", unknown)
            segments.append(GroundedSegment("DOC", text, sources))
        elif raw.tag == "FORMAL":
            if _DIGITS.search(text):
                return _refused("formal_contains_facts", unknown)
            segments.append(GroundedSegment("FORMAL", text))
        else:
            if not set(_DIGITS.findall(text)) <= user_numbers:
                return _refused("invented_user_detail", unknown)
            segments.append(GroundedSegment("USER", text))

    if not segments:
        return _refused("empty_letter", unknown)
    if not any(s.tag == "DOC" for s in segments):
        return _refused("no_document_basis", unknown)
    return LetterCheck(status="ready", reason="ok", segments=segments, unknown_ids=unknown)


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
