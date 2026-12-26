"""Template: show-cause affidavit in a contempt case, writ appeal pending (High Court of Orissa).
The wording is the department's own, taken from its "WA pending" affidavits."""

from collections.abc import Sequence
from datetime import date

from app.drafting.affidavit import (
    APPEAL_FIELDS,
    CASE_FIELDS,
    DEFAULTS,
    DEPONENT_FIELDS,
    HON,
    INTERIM_FIELDS,
    Statements,
    add_interim_order,
    add_introduction,
    annexure_line,
    derived_defaults,
    file_name,
    layout,
    regard,
    value_of,
)
from app.drafting.checks import (
    INDEX_PAGES,
    Issue,
    check_dates,
    check_deponent,
    check_fields,
    check_interim,
    check_reading,
    check_relief,
)
from app.drafting.document import CourtDocument
from app.drafting.fields import Facts
from app.drafting.rules import Rule
from app.drafting.word import AFFIDAVIT as PAGE_STYLE

__all__ = ["DEFAULTS", "PAGE_STYLE", "derived_defaults", "file_name"]

TEMPLATE_ID = "show_cause_wa_pending"
TEMPLATE_VERSION = 2
TITLE = "Show-cause affidavit: contempt case, writ appeal pending"
WHEN = (
    "The State's writ appeal is still pending. Asks the court for time until the appeal is decided."
)

FIELDS = (*CASE_FIELDS, *APPEAL_FIELDS, *INTERIM_FIELDS, *DEPONENT_FIELDS)
SPECS = {spec.name: spec for spec in FIELDS}
PROPOSED: tuple[str, ...] = ()
OWN_POINTS = "appeal"  # the paragraph after which the officer's own points stand
USUAL_LAWS: tuple[str, ...] = ()


def proposed(rules: Sequence[Rule]) -> dict[str, str]:
    """This format has no place for rules; the officer sees them beside the draft."""
    return {}


def check(facts: Facts, *, today: date, profile_age_recorded: date | None = None) -> list[Issue]:
    return [
        *check_fields(FIELDS, facts),
        *check_dates(facts, today=today),
        *check_interim(facts, today=today),
        *check_deponent(facts, today=today, profile_age_recorded=profile_age_recorded),
        *check_relief(facts),
        *check_reading(facts),
        INDEX_PAGES,
    ]


def render(facts: Facts, *, today: date) -> CourtDocument:
    wa = f"{value_of(facts, 'wa_number')}/{value_of(facts, 'wa_year')}"
    statements = Statements(facts.edits)
    add_introduction(statements, facts, order_apart=False)
    statements.add(
        "appeal",
        "records",
        f"That after receipt of the kind orders of the {HON} Court and after due "
        f"examination of the kind orders as above, the State had preferred W.A. No. {wa} "
        f"({value_of(facts, 'wa_parties')}) before this {HON} Court. The aforesaid writ appeal is "
        f"pending adjudication before the {HON} Court and the same is sub judice. The State "
        "Opposite Parties beg time till disposal of the W.A. for filing of compliance in respect "
        "of the kind orders passed in the writ petition depending on the final disposal of the "
        "writ appeal.",
        annexure_line(
            f"The copy of the status report of W.A. No. {wa} is marked and annexed herewith as ",
            facts,
        ),
    )
    add_interim_order(statements, facts, wa)
    statements.add(
        "regard",
        "submission",
        regard(
            facts,
            f"pendency of the writ appeal before this {HON} Court, some delay has occurred in "
            f"giving effect to the kind orders dtd.{value_of(facts, 'order_date')} passed in "
            f"W.P.(C) No.{value_of(facts, 'wp_number')}/{value_of(facts, 'wp_year')}.",
        ),
    )
    statements.add(
        "prayer",
        "submission",
        "That, the present Deponent therefore, most humbly prays for time till "
        "disposal of writ appeal to produce full and final compliance report in the matter and "
        "seeks appropriate order(s)/direction(s) or any other order as this "
        f"{HON} Court may think just and proper looking to the facts of the case.",
    )
    annexure = f"Copy of the status report of W.A. No. {wa}"
    return CourtDocument(
        title=TITLE,
        blocks=layout(facts, statements, annexure=annexure, today=today),
        parts=statements.parts,
    )
