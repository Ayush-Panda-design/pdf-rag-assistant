"""Grounding check for model answers: an answer is accepted only if it cites real sources.

The model is shown short ids (S1, S2, ...). Anything it cites must be one of those ids; the page
numbers and sections shown to the user come from our own records, never from the model's text.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.rag.context import ContextItem

Reason = Literal["ok", "model_refused", "empty_answer", "no_valid_citations"]


@dataclass(frozen=True)
class CitationCheck:
    reason: Reason
    answer: str = ""
    sources: list[ContextItem] = field(default_factory=list)  # cited, deduplicated, in order
    unknown_ids: list[str] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.reason == "ok"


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


def check_citations(
    *,
    answerable: bool,
    answer: str,
    cited_ids: Sequence[str],
    context: Sequence[ContextItem],
) -> CitationCheck:
    """Accept only a non-empty answer backed by at least one source that was actually provided.

    Unknown ids are dropped (and reported), but they never count as support: an answer whose
    only citations are invented is refused.
    """
    if not answerable:
        return CitationCheck(reason="model_refused")
    answer = answer.strip()
    if not answer:
        return CitationCheck(reason="empty_answer")

    sources, unknown = resolve_citations(cited_ids, context)
    if not sources:
        return CitationCheck(reason="no_valid_citations", unknown_ids=unknown)
    return CitationCheck(reason="ok", answer=answer, sources=sources, unknown_ids=unknown)
