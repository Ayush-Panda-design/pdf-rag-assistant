"""Template: show-cause affidavit in a contempt case whose order the Division Bench has already
set aside, so that the writ petition is pending again. The wording is the department's own, from
its "WPC pending" affidavit; it asks for the contempt petition to be dropped.

That is a strong thing to swear, so what the appeal order did is asked for piece by piece and
compared with the words of the appeal order the officer quotes."""

import re
from collections.abc import Sequence
from datetime import date

from app.drafting import affidavit
from app.drafting.affidavit import (
    APPEAL,
    APPEAL_FIELDS,
    CASE_FIELDS,
    DEPONENT_FIELDS,
    HON,
    Statements,
    add_introduction,
    annexure_line,
    derived_defaults,
    file_name,
    layout,
    quote,
    regard,
)
from app.drafting.checks import (
    INDEX_PAGES,
    Issue,
    check_dates,
    check_deponent,
    check_fields,
    check_reading,
    check_relief,
    date_of,
    year_of,
)
from app.drafting.document import CourtDocument
from app.drafting.fields import Facts, FieldSpec
from app.drafting.rules import Rule
from app.drafting.word import AFFIDAVIT as PAGE_STYLE

__all__ = ["PAGE_STYLE", "derived_defaults", "file_name"]

TEMPLATE_ID = "show_cause_order_set_aside"
TEMPLATE_VERSION = 2
TITLE = "Show-cause affidavit: order set aside in appeal, writ petition pending"
WHEN = (
    "The Division Bench has already set aside the order and sent the writ petition back, where "
    "it is pending. Asks the court to drop the contempt case."
)

_YES_NO = ("yes", "no")
_OWN_FIELDS = (
    FieldSpec("wa_order_date", "Date of the order in the writ appeal", APPEAL, "date"),
    FieldSpec(
        "wa_order_text",
        "The direction in the writ appeal (word for word)",
        APPEAL,
        "longtext",
        help="Copy the paragraphs that set the order aside and send the petition back, one "
        "paragraph per line, with their numbers.",
        max_chars=8000,
    ),
    FieldSpec(
        "wa_counter_directed",
        "Did it direct the State to file its counter affidavit?",
        APPEAL,
        "choice",
        options=_YES_NO,
    ),
    FieldSpec(
        "wa_expeditious",
        "Did it ask for the writ petition to be decided expeditiously?",
        APPEAL,
        "choice",
        options=_YES_NO,
    ),
    FieldSpec(
        "wa_status_quo",
        "Did it direct status quo until the writ petition is decided?",
        APPEAL,
        "choice",
        options=_YES_NO,
    ),
    FieldSpec(
        "wp_still_pending",
        "Is the writ petition still pending today?",
        APPEAL,
        "choice",
        options=_YES_NO,
        help="Check the case status before answering: the affidavit swears to it.",
    ),
)
FIELDS = (
    *CASE_FIELDS,
    *(s for s in APPEAL_FIELDS if s.name != "wa_parties"),
    *_OWN_FIELDS,
    *DEPONENT_FIELDS,
)
SPECS = {spec.name: spec for spec in FIELDS}
_LABELS = {spec.name: spec.label for spec in FIELDS}
DEFAULTS = {**affidavit.DEFAULTS, "contemnor_label": "Opp. Party"}
PROPOSED: tuple[str, ...] = ()
OWN_POINTS = "set_aside"  # the paragraph after which the officer's own points stand
USUAL_LAWS: tuple[str, ...] = ()


def proposed(rules: Sequence[Rule]) -> dict[str, str]:
    """This format has no place for rules; the officer sees them beside the draft."""
    return {}


# Whether the quoted appeal order says what the affidavit says it does.
_SET_ASIDE = re.compile(r"set(?:s|ting)?[\s-]+aside|quash", re.IGNORECASE)
_STATUS_QUO = re.compile(r"status[\s-]+quo", re.IGNORECASE)


def _check_appeal_order(facts: Facts, *, today: date) -> list[Issue]:
    issues: list[Issue] = []
    decided, order = date_of(facts, "wa_order_date"), date_of(facts, "order_date")
    wa_year = year_of(facts, "wa_year")

    def block(code: str, message: str, *fields: str) -> None:
        issues.append(Issue(code, "blocking", message, fields))

    if decided and decided > today:
        block(
            "appeal_order_in_future",
            "The date of the order in the writ appeal is in the future.",
            "wa_order_date",
        )
    if decided and order and decided < order:
        block(
            "appeal_decided_before_order",
            "The writ appeal was decided before the order it is said to set aside.",
            "wa_order_date",
            "order_date",
        )
    if decided and wa_year and decided.year < wa_year:
        block(
            "appeal_decided_before_filed",
            f"The order in the writ appeal is dated before the appeal's year ({wa_year}).",
            "wa_order_date",
            "wa_year",
        )
    if facts.value("wp_still_pending") == "no":
        block(
            "petition_not_pending",
            "This format says the writ petition is still pending. If it has been decided, this "
            "affidavit does not fit the case.",
            "wp_still_pending",
        )
    text = facts.value("wa_order_text")
    if text and not _SET_ASIDE.search(text):
        issues.append(
            Issue(
                "set_aside_not_quoted",
                "warning",
                "The quoted appeal order does not say that the order is set aside. The whole "
                "affidavit rests on that: quote the paragraph that says so.",
                ("wa_order_text",),
            )
        )
    claimed = facts.value("wa_status_quo")
    if text and claimed and (claimed == "yes") != bool(_STATUS_QUO.search(text)):
        issues.append(
            Issue(
                "status_quo_differs",
                "warning",
                "The answer about status quo does not match the quoted appeal order.",
                ("wa_status_quo", "wa_order_text"),
            )
        )
    return issues


def check(facts: Facts, *, today: date, profile_age_recorded: date | None = None) -> list[Issue]:
    return [
        *check_fields(FIELDS, facts),
        *check_dates(facts, today=today),
        *_check_appeal_order(facts, today=today),
        *check_deponent(facts, today=today, profile_age_recorded=profile_age_recorded),
        *check_relief(facts),
        *check_reading(facts),
        INDEX_PAGES,
    ]


def render(facts: Facts, *, today: date) -> CourtDocument:
    def v(name: str) -> str:
        return affidavit.value_of(facts, name, _LABELS)

    wa, wa_long = f"{v('wa_number')}/{v('wa_year')}", f"{v('wa_number')} of {v('wa_year')}"
    order, decided = v("order_date"), v("wa_order_date")
    wp = f"{v('wp_number')} of {v('wp_year')}"
    statements = Statements(facts.edits)
    add_introduction(statements, facts, order_apart=False)
    statements.add(
        "appeal",
        "records",
        f"That after receipt of the kind orders of the {HON} Court and after due examination of "
        f"the kind orders, the State had preferred W.A. No. {wa} before this {HON} Court. The "
        f"W.A. No. {wa} was disposed of on {decided} by the {HON} High Court with a direction as "
        "follows:",
        *quote(v("wa_order_text").splitlines()),
    )
    counter = (
        " and the State Opposite Parties were also directed to file their counter affidavit"
        if facts.value("wa_counter_directed") == "yes"
        else ""
    )
    expeditious = (
        " Further the Division Bench directed the Single Bench to dispose of the writ petition as "
        "expeditiously as possible."
        if facts.value("wa_expeditious") == "yes"
        else ""
    )
    status_quo = (
        " The Division Bench has ordered to maintain status quo until the disposal of the writ "
        "petition."
        if facts.value("wa_status_quo") == "yes"
        else ""
    )
    statements.add(
        "set_aside",
        "records",
        f"That, the Division Bench of the {HON} High Court vide order dated {decided} passed in "
        f"the writ appeal has set aside the order of the learned Single Bench dated {order} "
        f"passed in the W.P.(C) No. {wp} and directed for restoration of the said writ petition "
        f"before the {HON} Single Judge{counter}.{expeditious}{status_quo} The writ petition is "
        f"still pending for adjudication before this {HON} Court.",
        annexure_line(
            f"The extract of the relevant portion of the order dtd.{decided} passed in W.A. No. "
            f"{wa_long} is annexed and marked as ",
            facts,
        ),
    )
    statements.add(
        "no_cause",
        "submission",
        "That, the present contempt petition has been filed for non-compliance of the order dated "
        f"{order} passed in W.P.(C) No. {wp}, which has already been set aside by the {HON} "
        f"Division Bench of the High Court vide order dtd.{decided} restoring the writ petition "
        f"back to disposal of the {HON} Single Judge, which is pending. Therefore, no cause of "
        f"action arises as on date with regard to the order dated {order} passed in W.P.(C) No. "
        f"{wp} as it has already been set aside.",
    )
    statements.add(
        "regard",
        "submission",
        regard(
            facts,
            f"pendency of the captioned writ petition before this {HON} Court, the Deponent has "
            "become duty bound to await the result of the writ petition to proceed in the matter "
            "of compliance of the said kind orders.",
        ),
    )
    statements.add(
        "leave",
        "submission",
        f"That, the present Deponent therefore, craves leave of the {HON} Court to do the needful "
        f"with regard to compliance of the kind orders to be passed in the W.P.(C) No. {wp} soon "
        "after its disposal.",
    )
    statements.add(
        "prayer",
        "submission",
        f"That, considering the facts and submissions stated above, this {HON} Court may please "
        "consider the non-maintainability of the present contempt petition as it arises from the "
        f"earlier order of the {HON} Single Judge so passed in W.P.(C) No. {wp} which has been "
        f"set aside by the Division Bench in the order dtd.{decided}. As such, since the instant "
        "contempt petition is not maintainable, kind order may please be passed for dropping of "
        "the contempt petition in the larger interest of justice.",
    )
    annexure = (
        f"The extract of the relevant portion of the order dtd.{decided} passed in the W.A. No. "
        f"{wa_long}"
    )
    return CourtDocument(
        title=TITLE,
        blocks=layout(facts, statements, annexure=annexure, today=today),
        parts=statements.parts,
    )
