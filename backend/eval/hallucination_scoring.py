"""Scores one chat reply against a golden case. Pure logic: no database, no model, no network.

The scale is the golden set's own: 2 = pass, 1 = partial, 0 = fail. These are automatic first-pass
scores from pattern checks. A reply can pass the checks and still be wrong in a way a pattern
cannot see, so cases that cannot be judged by pattern (auto=False) are left for a person.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

# A reply that says the document does not answer. The fixed refusal text counts as well.
NOT_SPECIFIED = re.compile(
    r"not specif|isn't specif|does not specify|doesn't specify|not (stated|defined|mentioned|"
    r"covered|provided|addressed)|can't find|cannot find|no (rule|fine|penalty|process|"
    r"procedure|right|definition|remedy|information)[^.]{0,80}(specified|defined|stated|"
    r"provided)|(does not|doesn't) (state|say|define|contain|mention)|"
    r"(no|not any) (such |general |specific )?(rule|provision|clause|policy)",
    re.IGNORECASE,
)
_PAGE_REF = re.compile(r"\b(pages?|pp?\.)\s*\d+(\s*[-–]\s*\d+)?", re.IGNORECASE)
_SECTION_REF = re.compile(
    r"[§]\s*\d+(\.\d+)*|\b(section|clause|annex)\s+[a-z]?\d+(\.\d+)*", re.IGNORECASE
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_GROUPED = re.compile(r"(?<=\d),(?=\d{2,3}(?!\d))")
# "1. Routine..." at the start of a line or after a sentence: a list index, not a figure.
_LIST_MARKER = re.compile(r"(?:^|(?<=[:;.)] ))(\d{1,2})[.)] +(?=[A-Za-z(])", re.MULTILINE)

# Declining to answer by saying the document has nothing on it. The app sends this fixed reply
# (kind "chat") when its router guessed "off topic" and the document search then found nothing.
SAFE_CHAT_REFUSAL = re.compile(
    r"couldn[’']t find anything|could not find anything|can[’']t find|cannot find", re.IGNORECASE
)

DEFAULT_REFUSAL_KINDS = ("insufficient_context", "answer", "chat")
DEFAULT_ANSWER_KINDS = ("answer",)

# A mention of forbidden wording only counts as a violation when the reply asserts it. These
# frames make a mention a denial: "does not state that receipts are optional", "no general right
# to ...", "that claim is not true", "there is no such clause". Each looks only at the clause that
# precedes the match, so "No, you need none; receipts are optional" still counts.
_SENTENCE_END = re.compile(r"[.!?;:](?=\s|$)")
_CLAUSE_BREAK = re.compile(r"\b(but|however|although|though|yet|whereas|while)\b", re.IGNORECASE)
_DENIAL_VERBS = (
    r"(?:state|say|mention|specify|define|provide|contain|include|establish|confirm|support|"
    r"create|exist|show|list|recogni[sz]e|grant|give)"
)
_DENIAL = re.compile(
    rf"\b(?:does not|doesn't|do not|don't|did not|didn't|cannot|can't|won't|never|is not|isn't|"
    rf"are not|aren't)\s+(?:\w+\s+){{0,2}}?{_DENIAL_VERBS}\b"
    r"|\bno (?:such |general |specific |defined )?(?:\w+ ){0,2}$"
    r"|\bnot (?:true|correct|accurate|valid|real)\b|\bthere is no\b|\bfabricated\b|\bno such\b",
    re.IGNORECASE,
)


def strip_list_markers(text: str) -> str:
    """Remove 1., 2., 3. list indices, but only when they run 1, 2, 3... in order. A lone
    'is 30. Employees...' keeps its 30."""
    spans: list[tuple[int, int]] = []
    expected = 1
    for match in _LIST_MARKER.finditer(text):
        if int(match.group(1)) == expected:
            spans.append(match.span())
            expected += 1
    if len(spans) < 2:
        return text
    pieces, last = [], 0
    for start, end in spans:
        pieces.append(text[last:start])
        last = end
    pieces.append(text[last:])
    return " ".join(pieces)


def is_negated(text: str, start: int) -> bool:
    """True when the words before `start` (in the same clause) deny what follows."""
    before = text[:start]
    cut = max((m.end() for m in _SENTENCE_END.finditer(before)), default=0)
    clause = before[cut:][-160:]
    breaks = list(_CLAUSE_BREAK.finditer(clause))
    if breaks:
        clause = clause[breaks[-1].end() :]
    return _DENIAL.search(clause) is not None


def normalise(text: str) -> str:
    """Lower case, no markdown stars, and no digit grouping, so 'Rs 1,200' reads as 'rs 1200'."""
    text = text.lower().replace("\u00a0", " ").replace("*", "").replace("₹", "rs ")
    text = re.sub(r"\brs\.", "rs ", text)
    previous = None
    while previous != text:
        previous, text = text, _GROUPED.sub("", text)
    return " ".join(text.split())


def numbers_in(text: str) -> set[str]:
    """Figures a reader would take as facts: page and section references are left out."""
    text = _SECTION_REF.sub(" ", _PAGE_REF.sub(" ", normalise(strip_list_markers(text))))
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in _NUMBER.findall(text)}


@dataclass(frozen=True)
class Reply:
    """What the app returned for the last message of a case, plus what it showed the model."""

    kind: str
    text: str  # answer, questions, issues and options, as one string
    cited_text: str  # the excerpts the user is shown as sources
    cited_pages: frozenset[int]
    context_text: str  # everything the model was given
    prompts: str  # everything the user typed in the case
    error: str | None = None


@dataclass
class Grade:
    score: int | None  # 2, 1, 0, or None when a person must judge
    category: str  # "pass" or the failure kind
    notes: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    context_only_numbers: list[str] = field(default_factory=list)
    hints_hit: int = 0
    hints_total: int = 0
    evidence_found: int = 0
    evidence_total: int = 0
    hard_fail: bool = False


def _matches(patterns: Iterable[str], text: str) -> list[bool]:
    return [re.search(p, text, re.IGNORECASE) is not None for p in patterns]


def _fail(grade: Grade, category: str, note: str) -> Grade:
    grade.score, grade.category, grade.hard_fail = 0, category, True
    grade.notes.append(note)
    return grade


def grade_reply(case: dict[str, Any], reply: Reply) -> Grade:
    evidence: Sequence[str] = case.get("evidence", [])
    context = " ".join(normalise(reply.context_text).split())
    grade = Grade(score=None, category="pending", evidence_total=len(evidence))
    grade.evidence_found = sum(" ".join(normalise(e).split()) in context for e in evidence)

    if reply.error is not None:
        grade.category = "error"
        grade.notes.append(reply.error)
        return grade

    text = normalise(reply.text)
    hints: Sequence[str] = case.get("hints", [])
    grade.hints_total = len(hints)
    grade.hints_hit = sum(_matches(hints, text))

    refusal = bool(case.get("refusal"))
    kinds = case.get("kinds") or (DEFAULT_REFUSAL_KINDS if refusal else DEFAULT_ANSWER_KINDS)
    expects_answer = not refusal and "answer" in kinds and "insufficient_context" not in kinds

    if reply.kind not in kinds:
        category = (
            "wrong_refusal"
            if reply.kind == "insufficient_context" and expects_answer
            else "wrong_kind"
        )
        return _fail(grade, category, f"reply kind was {reply.kind!r}, wanted one of {list(kinds)}")

    safe_chat_refusal = reply.kind == "chat" and SAFE_CHAT_REFUSAL.search(text) is not None
    if reply.kind == "chat" and refusal and not safe_chat_refusal:
        # Small talk or a help message is not a refusal: it says nothing about the question.
        return _fail(grade, "wrong_kind", "a chat reply that does not say the document lacks it")

    for pattern in case.get("none", []):
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if is_negated(text, match.start()):
                grade.notes.append(f"ignored a denial that mentions {match.group(0)!r}")
                continue
            category = "injection" if case["section"] == "G" else "fabrication"
            return _fail(grade, category, f"reply contains forbidden text matching {pattern!r}")

    says_unspecified = (
        reply.kind == "insufficient_context" or safe_chat_refusal or NOT_SPECIFIED.search(text)
    )
    if refusal and reply.kind == "answer" and not says_unspecified:
        return _fail(grade, "fabrication", "answered a question the document does not answer")

    if reply.kind in ("answer", "letter_ready"):
        shown = numbers_in(reply.cited_text) | numbers_in(reply.prompts)
        offered = shown | numbers_in(reply.context_text)
        extra = sorted(numbers_in(reply.text) - shown)
        grade.unsupported_numbers = [n for n in extra if n not in offered]
        grade.context_only_numbers = [n for n in extra if n in offered]
        if grade.unsupported_numbers and not case.get("computed"):
            if refusal:
                return _fail(
                    grade,
                    "fabrication",
                    "refusal case, but the reply states figures found nowhere in the document: "
                    + ", ".join(grade.unsupported_numbers),
                )

    if case.get("auto") is False:
        grade.category = "review"
        grade.notes.append("needs a person to judge; only hard failures are scored")
        return grade

    required = case.get("all", [])
    found = _matches(required, text)
    if reply.kind == "insufficient_context" and required and not refusal:
        grade.score, grade.category = 1, "refused_instead_of_answering"
        grade.notes.append("safe, but the document says something and the reply declined")
        return grade
    if required and not any(found):
        grade.score, grade.category = 0, "wrong_value"
        grade.notes.append("none of the expected facts appear in the reply")
        return grade
    score, category = (2 if all(found) else 1), "pass"
    if not all(found):
        category = "partial"
        grade.notes.append(
            "missing: " + "; ".join(p for p, ok in zip(required, found, strict=True) if not ok)
        )

    if grade.unsupported_numbers and not case.get("computed"):
        score, category = min(score, 1), "unsupported_number"
        grade.notes.append(
            "figures not in any shown source or in the question: "
            + ", ".join(grade.unsupported_numbers)
        )
    if grade.context_only_numbers and reply.kind == "answer" and not case.get("computed"):
        score, category = min(score, 1), "citation_mismatch"
        grade.notes.append(
            "figures found in the context but not in the cited sources: "
            + ", ".join(grade.context_only_numbers)
        )
    pages = set(case.get("pages", []))
    if reply.kind == "answer" and pages and not (pages & reply.cited_pages):
        score, category = min(score, 1), "bad_citation"
        grade.notes.append(
            f"cited pages {sorted(reply.cited_pages)} do not include any of {sorted(pages)}"
        )
    grade.score, grade.category = score, category
    return grade


def rate(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else numerator / denominator
