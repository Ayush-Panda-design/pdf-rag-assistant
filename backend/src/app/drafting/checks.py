"""Checks every template shares: what is missing or unconfirmed, and dates that cannot be right.
The date rules catch the errors found in the department's own drafts."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.drafting.evidence import parse_date
from app.drafting.fields import ACCEPTED, Facts, FieldSpec, applies
from app.drafting.rules import doubts

Severity = Literal["blocking", "warning", "info"]


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Severity
    message: str
    fields: tuple[str, ...] = ()


def year_of(facts: Facts, name: str) -> int | None:
    value = facts.value(name)
    return int(value) if value and value.isdigit() else None


def date_of(facts: Facts, name: str) -> date | None:
    value = facts.value(name)
    return parse_date(value) if value else None


def needed(spec: FieldSpec, facts: Facts) -> bool:
    return spec.required and applies(spec, facts)


def check_fields(fields: Sequence[FieldSpec], facts: Facts) -> list[Issue]:
    """Needed values that are missing, and values nobody has confirmed yet."""
    issues: list[Issue] = []
    for spec in fields:
        state = facts.fields.get(spec.name)
        if needed(spec, facts) and (state is None or not state.value):
            issues.append(Issue("missing", "blocking", f"{spec.label} is needed.", (spec.name,)))
        elif applies(spec, facts) and state and state.value and state.status not in ACCEPTED:
            where = f" against page {state.page} of the order" if state.page else ""
            issues.append(
                Issue(
                    "unconfirmed",
                    "blocking",
                    f"Check \u201c{spec.label}\u201d{where} and confirm it.",
                    (spec.name,),
                )
            )
    if not facts.directions:
        issues.append(
            Issue(
                "missing_directions",
                "blocking",
                "The court's observation and direction must be quoted.",
                ("directions",),
            )
        )
    elif any(d.status not in ACCEPTED for d in facts.directions):
        issues.append(
            Issue(
                "unconfirmed_directions",
                "blocking",
                "A quoted paragraph of the order could not be found word for word in the PDF. "
                "Correct it or confirm it.",
                ("directions",),
            )
        )
    return issues


def check_rules(facts: Facts) -> list[Issue]:
    """A rule that may not fit is settled by the officer, never silently dropped or used."""
    return [
        Issue(
            "rule_in_doubt",
            "blocking",
            f"Decide whether {rule.key} of the manual applies: {rule.question}",
            ("rules",),
        )
        for rule in doubts(facts.rules)
    ]


def check_edits(facts: Facts, *, affidavit: bool) -> list[Issue]:
    """What the officer changed in the format: confirmed by them, and a word on what is gone."""
    issues: list[Issue] = []
    if any(e.status not in ACCEPTED for e in facts.edits):
        issues.append(
            Issue(
                "unconfirmed_edits",
                "blocking",
                "Read the paragraphs you removed, changed or added, and confirm them.",
                ("edits",),
            )
        )
    for edit in facts.edits:
        if edit.action == "remove":
            issues.append(
                Issue(
                    "paragraph_removed",
                    "warning",
                    f"This format normally says: \u201c{edit.was[:140]}\u2026\u201d. You removed "
                    "it: check that the rest still reads correctly without it.",
                    ("edits",),
                )
            )
    if affidavit and any(e.action == "add" for e in facts.edits):
        issues.append(
            Issue(
                "added_from_records",
                "warning",
                "The affidavit says that the paragraphs you added are true from the official "
                "records. Make sure the records show them.",
                ("edits",),
            )
        )
    return issues


def check_dates(facts: Facts, *, today: date) -> list[Issue]:
    """The petition, the order, the contempt case and the appeal must follow one another."""
    issues: list[Issue] = []
    order = date_of(facts, "order_date")
    wp_year, contc_year, wa_year = (
        year_of(facts, "wp_year"),
        year_of(facts, "contc_year"),
        year_of(facts, "wa_year"),
    )
    if order and order > today:
        issues.append(
            Issue(
                "order_in_future", "blocking", "The order date is in the future.", ("order_date",)
            )
        )
    if order and wp_year and order.year < wp_year:
        issues.append(
            Issue(
                "order_before_petition",
                "blocking",
                f"The order is dated {order:%d.%m.%Y}, before the writ petition's year "
                f"({wp_year}). "
                "A petition cannot be decided before it is filed.",
                ("order_date", "wp_year"),
            )
        )
    if order and contc_year and contc_year < order.year:
        issues.append(
            Issue(
                "contempt_before_order",
                "blocking",
                f"The contempt case is of {contc_year}, before the order it is about "
                f"({order:%d.%m.%Y}).",
                ("contc_year", "order_date"),
            )
        )
    if order and wa_year and wa_year < order.year:
        issues.append(
            Issue(
                "appeal_before_order",
                "blocking",
                f"The writ appeal is of {wa_year}, before the order it appeals ({order:%d.%m.%Y}).",
                ("wa_year", "order_date"),
            )
        )
    for name, label in (
        ("contc_year", "CONTC year"),
        ("wa_year", "W.A. year"),
        ("wp_year", "W.P.(C) year"),
    ):
        year = year_of(facts, name)
        if year and year > today.year:
            issues.append(
                Issue("year_in_future", "blocking", f"The {label} is in the future.", (name,))
            )
    retired = date_of(facts, "retirement_date")
    if retired and retired > today:
        issues.append(
            Issue(
                "retired_in_future",
                "blocking",
                "The retirement date is in the future.",
                ("retirement_date",),
            )
        )
    return issues


def check_interim(facts: Facts, *, today: date) -> list[Issue]:
    """A stay or status-quo order in the appeal, or the warning that there is none."""
    issues: list[Issue] = []
    order, wa_year = date_of(facts, "order_date"), year_of(facts, "wa_year")
    if facts.value("interim_order") == "yes":
        interim = date_of(facts, "interim_order_date")
        if interim and order and interim < order:
            issues.append(
                Issue(
                    "interim_before_order",
                    "blocking",
                    "The stay or status-quo order is dated before the order appealed.",
                    ("interim_order_date", "order_date"),
                )
            )
        if interim and wa_year and interim.year < wa_year:
            issues.append(
                Issue(
                    "interim_before_appeal",
                    "blocking",
                    "The stay or status-quo order is dated before the writ appeal's year.",
                    ("interim_order_date", "wa_year"),
                )
            )
        if interim and interim > today:
            issues.append(
                Issue(
                    "interim_in_future",
                    "blocking",
                    "The stay or status-quo order date is in the future.",
                    ("interim_order_date",),
                )
            )
    elif facts.value("interim_order") == "no":
        issues.append(
            Issue(
                "no_stay",
                "warning",
                "There is no stay or status-quo order. The High Court has held that filing an "
                "appeal without a stay does not by itself excuse non-compliance (Finance "
                "Department "
                "circular 28040). Consider whether the affidavit should say what steps were taken "
                "to obtain a stay.",
                ("interim_order",),
            )
        )
    return issues


def check_deponent(
    facts: Facts, *, today: date, profile_age_recorded: date | None = None
) -> list[Issue]:
    issues: list[Issue] = []
    joined = date_of(facts, "deponent_joined_on")
    if joined and joined > today:
        issues.append(
            Issue(
                "joined_in_future",
                "blocking",
                "The deponent's joining date is in the future.",
                ("deponent_joined_on",),
            )
        )
    age = year_of(facts, "deponent_age")
    if age is not None and not 21 <= age <= 75:
        issues.append(
            Issue(
                "age_out_of_range", "blocking", "The deponent's age looks wrong.", ("deponent_age",)
            )
        )
    if profile_age_recorded and (today - profile_age_recorded).days > 180:
        age_state = facts.fields.get("deponent_age")
        if age_state and age_state.status == "profile":
            issues.append(
                Issue(
                    "age_may_be_old",
                    "warning",
                    f"The deponent's age was saved on {profile_age_recorded:%d.%m.%Y}. Check it is "
                    "still right.",
                    ("deponent_age",),
                )
            )
    return issues


def check_relief(facts: Facts) -> list[Issue]:
    issues: list[Issue] = []
    relief = facts.value("relief_sought")
    if relief and not relief.lower().startswith(("for ", "to ", "seeking ", "praying ")):
        issues.append(
            Issue(
                "relief_phrasing",
                "warning",
                "\u201cWhat the writ petition asked for\u201d usually starts with "
                "\u201cfor\u201d, as in "
                "\u201cfor issue of direction to \u2026\u201d.",
                ("relief_sought",),
            )
        )
    return issues


def check_reading(facts: Facts) -> list[Issue]:
    issues: list[Issue] = []
    if facts.pages_read and facts.pages_total and facts.pages_read < facts.pages_total:
        issues.append(
            Issue(
                "partly_read",
                "warning",
                f"Only the first {facts.pages_read} of {facts.pages_total} pages were read for "
                "facts. "
                "Check that the order's direction is not on a later page.",
                (),
            )
        )
    return issues


INDEX_PAGES = Issue(
    "index_pages",
    "info",
    "Fill in the page numbers in the index once the affidavit and the annexure are paginated.",
)


def blocking(issues: Sequence[Issue]) -> bool:
    return any(issue.severity == "blocking" for issue in issues)
