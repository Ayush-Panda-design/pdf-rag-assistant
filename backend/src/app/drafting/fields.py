"""The facts a template needs, where each value came from, and validation of what an officer
types. Stored as JSON on the draft (see `Facts.to_json` / `Facts.from_json`)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from app.drafting.edits import Edit
from app.drafting.evidence import parse_date, tidy
from app.drafting.rules import Rule

Kind = Literal["number", "year", "date", "text", "longtext", "choice"]

# Where a value came from. Only FOUND, ENTERED, PROFILE and DEFAULT may go into an exported
# document; CHECK means the model proposed it but the code could not confirm it in the source.
Status = Literal["found", "check", "entered", "profile", "default"]
ACCEPTED: frozenset[str] = frozenset({"found", "entered", "profile", "default"})


@dataclass(frozen=True)
class FieldSpec:
    name: str
    label: str
    group: str
    kind: Kind
    required: bool = True
    extract: bool = False  # the model is asked for it
    paraphrase: bool = False  # the model's value is its own words: always needs confirming
    options: tuple[str, ...] = ()
    help: str = ""
    profile: bool = False  # filled from, and saved to, the officer's profile
    # Asked for only while another field has one of these values, for example the date of a stay.
    only_if: tuple[str, tuple[str, ...]] | None = None
    max_chars: int | None = None  # instead of the kind's usual limit


@dataclass(frozen=True)
class FieldState:
    value: str | None = None
    status: Status = "entered"
    page: int | None = None
    quote: str | None = None  # the source words that state it, for the officer to compare


@dataclass(frozen=True)
class Direction:
    """A paragraph of the court's order, quoted word for word in the affidavit."""

    text: str
    page: int | None
    status: Status


@dataclass(frozen=True)
class Facts:
    fields: Mapping[str, FieldState] = field(default_factory=dict)
    directions: Sequence[Direction] = ()
    pages_read: int | None = None  # how many pages of the source the model saw
    pages_total: int | None = None
    edits: Sequence[Edit] = ()  # paragraphs the officer removed, reworded or added
    rules: Sequence[Rule] = ()  # what the rule book says on the claim, for the officer to confirm
    told: str = ""  # what the officer wrote about the case, to judge which rules fit it

    def value(self, name: str) -> str | None:
        state = self.fields.get(name)
        return state.value if state else None

    def to_json(self) -> dict[str, Any]:
        return {
            "fields": {
                name: {"value": s.value, "status": s.status, "page": s.page, "quote": s.quote}
                for name, s in self.fields.items()
            },
            "directions": [
                {"text": d.text, "page": d.page, "status": d.status} for d in self.directions
            ],
            "pages_read": self.pages_read,
            "pages_total": self.pages_total,
            "edits": [edit.to_json() for edit in self.edits],
            "rules": [rule.to_json() for rule in self.rules],
            "told": self.told,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Facts":
        return cls(
            fields={
                name: FieldState(
                    value=raw.get("value"),
                    status=raw.get("status", "entered"),
                    page=raw.get("page"),
                    quote=raw.get("quote"),
                )
                for name, raw in (data.get("fields") or {}).items()
            },
            directions=[
                Direction(text=d["text"], page=d.get("page"), status=d.get("status", "entered"))
                for d in data.get("directions") or []
            ],
            pages_read=data.get("pages_read"),
            pages_total=data.get("pages_total"),
            edits=[Edit.from_json(e) for e in data.get("edits") or []],
            rules=[Rule.from_json(r) for r in data.get("rules") or []],
            told=data.get("told") or "",
        )

    def with_fields(self, updates: Mapping[str, FieldState]) -> "Facts":
        return replace(self, fields={**self.fields, **updates})


def applies(spec: FieldSpec, facts: Facts) -> bool:
    return spec.only_if is None or facts.value(spec.only_if[0]) in spec.only_if[1]


class InvalidValue(ValueError):
    def __init__(self, name: str, message: str) -> None:
        super().__init__(f"{name}: {message}")
        self.name = name
        self.message = message


_LIMITS = {"text": 300, "longtext": 3000}


def clean_value(spec: FieldSpec, raw: str | None) -> str | None:
    """What an officer typed, validated and normalised; None for an empty optional field."""
    value = tidy(raw) if raw is not None and spec.kind != "longtext" else (raw or "").strip()
    if spec.kind == "longtext":
        value = "\n".join(tidy(line) for line in value.splitlines() if line.strip())
    if not value:
        return None
    if spec.kind == "number" and not re.fullmatch(r"\d{1,7}", value):
        raise InvalidValue(spec.name, f"{spec.label} must be a number, for example 7580.")
    if spec.kind == "year" and not (re.fullmatch(r"\d{4}", value) and 1950 <= int(value) <= 2100):
        raise InvalidValue(spec.name, f"{spec.label} must be a year, for example 2024.")
    if spec.kind == "date":
        parsed = parse_date(value)
        if parsed is None:
            raise InvalidValue(spec.name, f"{spec.label} must be a date as DD.MM.YYYY.")
        value = parsed.strftime("%d.%m.%Y")
    if spec.kind == "choice" and value not in spec.options:
        raise InvalidValue(spec.name, f"{spec.label} must be one of: {', '.join(spec.options)}.")
    limit = spec.max_chars or _LIMITS.get(spec.kind)
    if limit and len(value) > limit:
        raise InvalidValue(spec.name, f"{spec.label} is too long.")
    return value
