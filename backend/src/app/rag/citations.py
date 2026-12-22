"""Grounding check for model answers, claim by claim.

The model is shown short ids (S1, S2, ...) and returns its answer as claims, each with the ids
of the sources that state it. Each claim is checked on its own: a fact claim is kept only if it
cites at least one id that was actually supplied. The page numbers and sections shown to the user
come from our own records, never from the model's text.

What this check does NOT establish: that the cited passage says what the claim says. It only
proves the claim points at a passage the model was given. Whether the passage supports it is for
the reader (who sees the passage) and, later, for a separate entailment check.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from app.rag.context import ContextItem

Reason = Literal["ok", "model_refused", "empty_answer", "no_valid_citations"]
ClaimKind = Literal["fact", "not_stated"]

# A not_stated claim says the document is silent on something. It must not smuggle in a fact.
_DIGIT = re.compile(r"\d")
# A claim that starts a list item goes on its own line when the answer is put together.
_LIST_ITEM = re.compile(r"^(?:[-*\u2022]|\d{1,2}[.)]|\(?[a-z]\))\s")


class RawClaim(Protocol):
    kind: ClaimKind
    text: str
    citations: list[str]


@dataclass(frozen=True)
class CheckedClaim:
    kind: ClaimKind
    text: str
    sources: list[ContextItem] = field(default_factory=list)  # cited, deduplicated, in order


@dataclass(frozen=True)
class CitationCheck:
    reason: Reason
    claims: list[CheckedClaim] = field(default_factory=list)  # the claims kept, in order
    dropped: int = 0  # fact claims removed because they cited nothing that was supplied
    unknown_ids: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.reason == "ok"

    @property
    def answer(self) -> str:
        return render_claims(self.claims)

    @property
    def sources(self) -> list[ContextItem]:
        """Every source cited by a kept claim, deduplicated, in first-cited order."""
        seen: list[ContextItem] = []
        for claim in self.claims:
            for item in claim.sources:
                if item not in seen:
                    seen.append(item)
        return seen


def _normalise(source_id: str) -> str:
    return source_id.strip().strip("[]()").strip()


def resolve_citations(
    cited_ids: Sequence[str], context: Sequence[ContextItem]
) -> tuple[list[ContextItem], list[str]]:
    """Map cited ids to the sources actually provided. Returns (sources, unknown_ids).

    Sources are deduplicated and keep citation order; ids that were never provided are reported.
    """
    by_id = {item.source_id: item for item in context}
    sources: list[ContextItem] = []
    unknown: list[str] = []
    for raw in cited_ids:
        source_id = _normalise(raw)
        item = by_id.get(source_id)
        if item is None:
            unknown.append(source_id)
        elif item not in sources:
            sources.append(item)
    return sources, unknown


def check_claims(
    *,
    answerable: bool,
    claims: Sequence[RawClaim],
    context: Sequence[ContextItem],
) -> CitationCheck:
    """Keep each fact claim that cites at least one supplied source; drop the others.

    A not_stated claim ("the document does not say how to appeal") is kept without citations,
    but only if it contains no digits: it may report a gap, never add a figure or date. The
    answer is accepted only if at least one fact claim survives. Unknown ids never count as
    support, and are reported.
    """
    if not answerable:
        return CitationCheck(reason="model_refused")

    kept: list[CheckedClaim] = []
    unknown: list[str] = []
    dropped = 0
    for raw in claims:
        text = raw.text.strip()
        if not text:
            continue
        sources, missing = resolve_citations(raw.citations, context)
        unknown.extend(missing)
        if raw.kind == "not_stated":
            if raw.citations or _DIGIT.search(text):
                dropped += 1  # a "not stated" claim carrying facts is treated as an uncited fact
            else:
                kept.append(CheckedClaim(kind="not_stated", text=text))
            continue
        if sources:
            kept.append(CheckedClaim(kind="fact", text=text, sources=sources))
        else:
            dropped += 1

    if not any(c.kind == "fact" for c in kept):
        reason: Reason = "no_valid_citations" if dropped or unknown else "empty_answer"
        return CitationCheck(reason=reason, dropped=dropped, unknown_ids=unknown)
    return CitationCheck(reason="ok", claims=kept, dropped=dropped, unknown_ids=unknown)


def render_claims(claims: Sequence[CheckedClaim]) -> str:
    """Join claims into the answer text: list items on their own lines, sentences run on."""
    parts: list[str] = []
    for claim in claims:
        if parts:
            parts.append("\n" if _LIST_ITEM.match(claim.text) else " ")
        parts.append(claim.text)
    return "".join(parts)
