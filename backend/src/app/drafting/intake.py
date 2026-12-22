"""Turns what the model proposed into facts the officer can trust or must check.

A proposed value becomes FOUND only when its quote is on a page of the source and the value is
in the quote. Anything else is CHECK: shown with the page and quote, and blocking export until
the officer confirms or corrects it. A paraphrase (what the petition asked for) is always CHECK.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.drafting.evidence import (
    PageText,
    dates_in,
    find_quote,
    format_date,
    number_in,
    parse_date,
    tidy,
    words_in,
)
from app.drafting.fields import Direction, FieldSpec, FieldState, InvalidValue, clean_value

MAX_DIRECTIONS = 12
_MAX_DIRECTION_CHARS = 3000


@dataclass(frozen=True)
class Proposal:
    field: str
    value: str
    page: int
    quote: str


def _value(spec: FieldSpec, raw: str) -> str | None:
    if spec.kind == "date" and parse_date(raw) is None:
        found = dates_in(raw)  # "22nd November, 2023" -> 22.11.2023
        raw = format_date(found[0]) if len(found) == 1 else raw
    try:
        return clean_value(spec, raw)
    except InvalidValue:
        return None


def _stated(spec: FieldSpec, value: str, quote: str) -> bool:
    if spec.kind in ("number", "year"):
        return number_in(value, quote)
    if spec.kind == "date":
        parsed = parse_date(value)
        return parsed is not None and parsed in dates_in(quote)
    return words_in(value, quote)


def accept_facts(
    specs: Mapping[str, FieldSpec], proposals: Sequence[Proposal], pages: Sequence[PageText]
) -> dict[str, FieldState]:
    accepted: dict[str, FieldState] = {}
    for proposal in proposals:
        spec = specs.get(proposal.field)
        if spec is None or not spec.extract:
            continue
        value = _value(spec, proposal.value)
        if value is None:
            continue  # not a usable value (for example "not stated"): leave the field empty
        page = find_quote(proposal.quote, pages, proposal.page)
        found = page is not None and not spec.paraphrase and _stated(spec, value, proposal.quote)
        state = FieldState(
            value=value,
            status="found" if found else "check",
            page=page if page is not None else proposal.page,
            quote=tidy(proposal.quote)[:600] or None,
        )
        previous = accepted.get(spec.name)
        if previous is None or (previous.status == "check" and state.status == "found"):
            accepted[spec.name] = state
    return accepted


def accept_directions(
    proposed: Sequence[tuple[int, str]], pages: Sequence[PageText]
) -> list[Direction]:
    out: list[Direction] = []
    for page, text in proposed[:MAX_DIRECTIONS]:
        clean = tidy(text)[:_MAX_DIRECTION_CHARS]
        if not clean:
            continue
        where = find_quote(clean, pages, page)
        out.append(
            Direction(
                text=clean,
                page=where if where is not None else page,
                status="found" if where is not None else "check",
            )
        )
    return out
