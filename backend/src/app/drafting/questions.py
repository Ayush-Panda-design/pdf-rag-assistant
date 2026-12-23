"""The questions the chat asks to complete a court document, and which of the officer's replies may
go into it. A value counts only if the officer really wrote it."""

from collections.abc import Collection, Mapping, Sequence

from app.drafting.evidence import dates_in, number_in, parse_date, words_in
from app.drafting.fields import FieldSpec, FieldState, InvalidValue, clean_value

MAX_QUESTIONS = 5

# Facts an officer gives in one breath are asked for together. {} is what is missing of them.
_TOGETHER: tuple[tuple[tuple[str, ...], str], ...] = (
    (("contc_number", "contc_year"), "The contempt case number and year (CONTC No. \u2026/\u2026)"),
    (("wp_number", "wp_year"), "The writ petition number and year (W.P.(C) No. \u2026/\u2026)"),
    (("wa_number", "wa_year"), "The writ appeal number and year (W.A. No. \u2026/\u2026)"),
    (
        ("related_wa_number", "related_wa_year"),
        "The writ appeal number and year (W.A. No. \u2026/\u2026)",
    ),
    (
        (
            "deponent_name",
            "deponent_age",
            "deponent_parent",
            "deponent_designation",
            "deponent_joined_on",
        ),
        "About the officer who will swear the affidavit: {}",
    ),
)
_WORDING = {
    "contemnor_caption": "Who the contempt case names as contemnor, with their post",
    "interim_order": "Whether the court gave a stay or status-quo order in the writ appeal",
    "petitioner_retired": "Whether the petitioner has retired",
    "rules_relied_on": "Which law the order goes against: I found none in the manual for "
    "this claim",
    "reasons": "The reasons for your decision: I found no rule in the manual for this claim",
    "decision": "Your decision: allow the claim, reject it, or defer it until the writ appeal is "
    "decided",
}


def questions(missing: Sequence[str], specs: Mapping[str, FieldSpec]) -> list[str]:
    """What to ask for, in the order of the form."""
    asked: list[str] = []
    for name in missing:
        if name not in specs:
            continue
        together = next((group for group in _TOGETHER if name in group[0]), None)
        if together is None:
            text = _WORDING.get(name, specs[name].label)
        else:
            names, wording = together
            text = wording.format(
                ", ".join(
                    specs[n].label[0].lower() + specs[n].label[1:] for n in names if n in missing
                )
            )
        if text not in asked:
            asked.append(text)
    return asked


def accept_answers(
    specs: Mapping[str, FieldSpec],
    allowed: Collection[str],
    answers: Sequence[tuple[str, str]],
    message: str,
) -> dict[str, FieldState]:
    """`answers` are (field, value) as the model read them in `message`. What the officer wrote is
    taken as entered; a choice is the model's reading of their words, so they confirm it."""
    accepted: dict[str, FieldState] = {}
    for name, raw in answers:
        spec = specs.get(name)
        if spec is None or name not in allowed:
            continue
        try:
            value = clean_value(spec, raw)
        except InvalidValue:
            continue
        if value is None:
            continue
        if spec.kind == "choice":
            accepted[name] = FieldState(value, "check")
        elif _written(spec, value, message):
            accepted[name] = FieldState(value, "entered")
    return accepted


def _written(spec: FieldSpec, value: str, message: str) -> bool:
    if spec.kind in ("number", "year"):
        return number_in(value, message)
    if spec.kind == "date":
        return parse_date(value) in dates_in(message)
    return words_in(value, message)
