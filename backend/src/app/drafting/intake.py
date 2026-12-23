"""Turns what the model proposed into facts the officer can trust or must check.

A proposed value becomes FOUND only when its quote is on a page of the source and the value is
in the quote. Anything else is CHECK: shown with the page and quote, and blocking export until
the officer confirms or corrects it. A paraphrase (what the petition asked for) is always CHECK.
"""

import re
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

# Case numbers an officer writes in the request itself: "the State filed W.A. No. 2001/2024".
_IN_REQUEST = {
    "wa": re.compile(
        r"\b(?:W\.?\s*A\.?|writ\s+appeal)\s*(?:No\.?)?\s*(\d{1,7})\s*(?:/|\bof\b)\s*(\d{4})\b",
        re.IGNORECASE,
    ),
    "contc": re.compile(
        r"\b(?:CONTC|contempt\s+(?:case|petition))\s*(?:No\.?)?\s*(\d{1,7})\s*(?:/|\bof\b)\s*(\d{4})\b",
        re.IGNORECASE,
    ),
}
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


def facts_in_request(request: str) -> dict[str, FieldState]:
    """The writ appeal's and the contempt case's numbers, when the officer gave exactly one."""
    out: dict[str, FieldState] = {}
    for prefix, pattern in _IN_REQUEST.items():
        found = set(pattern.findall(request))
        if len(found) == 1:
            number, year = found.pop()
            out[f"{prefix}_number"] = FieldState(number, "entered")
            out[f"{prefix}_year"] = FieldState(year, "entered")
    if "wa_number" in out:  # the speaking order asks for the same appeal under its own names
        out["related_wa_number"], out["related_wa_year"] = out["wa_number"], out["wa_year"]
    return out


def may_give_details(request: str) -> bool:
    """More than a plain "write the speaking order, we reject the claim": worth reading for the
    file number, the addresses and other facts that no court order holds."""
    return ":" in request or len(request.split()) > 20


def facts_told(
    fields: Mapping[str, FieldState],
    directions: Sequence[Direction],
    known: Mapping[str, FieldState],
) -> tuple[dict[str, FieldState], list[Direction]]:
    """Facts read from the officer's request instead of an order: there is no page to compare them
    with, so the officer confirms each. A number already `known` as the appeal's is no other's."""
    numbers = {s.value for n, s in known.items() if n.endswith("_number")}
    return (
        {
            n: FieldState(s.value, "check")
            for n, s in fields.items()
            if n not in known and not (n.endswith("_number") and s.value in numbers)
        },
        [Direction(d.text, None, "check") for d in directions],
    )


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
