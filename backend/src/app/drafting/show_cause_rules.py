"""Template: show-cause affidavit in a contempt case, writ appeal pending because the order goes
against the service Rules. The wording is the department's own, from its sample
affidavits; the index page comes first, as it does there."""

from datetime import date

from app.drafting import affidavit, show_cause
from app.drafting.affidavit import (
    APPEAL,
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
)
from app.drafting.checks import Issue, check_fields
from app.drafting.document import CourtDocument
from app.drafting.fields import Facts, FieldSpec
from app.drafting.word import AFFIDAVIT as PAGE_STYLE

__all__ = ["DEFAULTS", "PAGE_STYLE", "derived_defaults", "file_name"]

TEMPLATE_ID = "show_cause_wa_pending_rules"
TEMPLATE_VERSION = 1
TITLE = "Show-cause affidavit: writ appeal pending, order goes against the Rules"
WHEN = (
    "The writ appeal is pending because carrying out the order would go against the service "
    "Rules. Names those Rules and asks for time until the appeal is decided."
)
COURT = "IN THE HON\u2019BLE HIGH COURT OF ORISSA: CUTTACK"

RULES = FieldSpec(
    "rules_relied_on",
    "Rules the order goes against",
    APPEAL,
    "longtext",
    help="One per line. These are the three the department usually cites: keep only the ones "
    "that apply to this petitioner.",
)
FIELDS = (*CASE_FIELDS, RULES, *APPEAL_FIELDS, *INTERIM_FIELDS, *DEPONENT_FIELDS)
SPECS = {spec.name: spec for spec in FIELDS}
_LABELS = {spec.name: spec.label for spec in FIELDS}
# Offered to the officer, who must confirm or correct it before the affidavit can be downloaded.
PROPOSED = {
    "rules_relied_on": "Orissa Education (Leave of Teachers and other Members of the Staff of "
    "Aided Educational Institutions) Rules, 1977\n"
    "Orissa Aided Educational Institutions\u2019 Employees Retirement Benefit Rules, 1981\n"
    "Orissa Aided Educational Institutions General Provident Funds Rules, 1983"
}


def check(facts: Facts, *, today: date, profile_age_recorded: date | None = None) -> list[Issue]:
    common = show_cause.check(facts, today=today, profile_age_recorded=profile_age_recorded)
    own = [i for i in check_fields((RULES,), facts) if RULES.name in i.fields]
    return [*own, *common]


def _listed(value: str) -> str:
    """One per line -> "the A, the B and the C"."""
    items = [f"the {line.strip().rstrip('.,;')}" for line in value.splitlines() if line.strip()]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def render(facts: Facts, *, today: date) -> CourtDocument:
    def v(name: str) -> str:
        return affidavit.value_of(facts, name, _LABELS)

    wa, order = f"{v('wa_number')}/{v('wa_year')}", v("order_date")
    wp = f"{v('wp_number')} of {v('wp_year')}"
    statements = Statements()
    add_introduction(statements, facts)
    statements.add(
        "records",
        f"That after receipt of the kind orders of the {HON} Court and after due examination of "
        "the eligibility of the petitioner in consonance with the kind orders as above, it could "
        "be found that implementation of the said orders goes against the service condition and "
        f"service benefits reflected in {_listed(v('rules_relied_on'))}.",
    )
    statements.add(
        "records",
        "That, in view of the above position of law it was decided to file appeal against the "
        f"orders dtd.{order} passed in W.P.(C) No. {wp}. Accordingly, W.A. No. {wa} has been "
        f"filed before the {HON} Court and the matter is pending adjudication.",
        annexure_line(
            f"The copy of the status report of the W.A. No. {wa} ({v('wa_parties')}) is annexed "
            "and marked as ",
            facts,
            " for kind perusal.",
        ),
    )
    add_interim_order(statements, facts, wa)
    statements.add(
        "submission",
        regard(
            facts,
            f"pendency of the writ appeal before the {HON} Division Bench of this {HON} Court, "
            "the Deponent has become duty bound to await the result of the writ appeal so "
            "preferred by the State to proceed in the matter of compliance of the said kind "
            "orders.",
        ),
    )
    statements.add(
        "submission",
        f"That, the present Deponent therefore, craves leave of the {HON} Court to do the needful "
        f"with regard to compliance of the kind orders dtd.{order} in the W.P.(C) No. {wp} soon "
        f"after the disposal of the W.A. No. {wa}.",
    )
    statements.add(
        "submission",
        f"That, considering the facts and submissions stated above, this {HON} Court may please "
        "consider to pass necessary orders for allowing time till disposal of the writ appeal to "
        f"file necessary compliance report as against the order dtd.{order} passed in W.P.(C) "
        f"No. {wp} in the interest of justice.",
    )
    blocks = layout(
        facts,
        statements,
        annexure=f"Copy of the status report of W.A. No. {wa}",
        today=today,
        court=COURT,
        notary="CUTTACK",
        index_first=True,
    )
    return CourtDocument(title=TITLE, blocks=blocks)
