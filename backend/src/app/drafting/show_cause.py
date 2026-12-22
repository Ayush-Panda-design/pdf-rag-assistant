"""Template: show-cause affidavit in a contempt case, writ appeal pending (High Court of Orissa).

The wording is the department's own, taken from its "WA pending" affidavits; only obvious typing
slips are corrected ("do here by", "subjudice", "is my submissions"). Paragraphs are numbered,
and the verification clause's paragraph ranges are computed from that numbering, so they can no
longer disagree with the affidavit (the samples copied them between files).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.drafting.document import (
    Align,
    CourtDocument,
    PageBreak,
    Paragraph,
    Run,
    Table,
    para,
)
from app.drafting.evidence import parse_date
from app.drafting.fields import ACCEPTED, Direction, Facts, FieldSpec, FieldState

TEMPLATE_ID = "show_cause_wa_pending"
TEMPLATE_VERSION = 1
TITLE = "Show-cause affidavit: contempt case, writ appeal pending"

COURT = "IN THE HON\u2019BLE HIGH COURT OF ORISSA, CUTTACK"
HON = "Hon\u2019ble"

_CASE, _APPEAL, _DEPONENT = "The case", "The writ appeal", "The deponent"

FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "contc_number",
        "CONTC number",
        _CASE,
        "number",
        extract=True,
        help="The contempt case number, from the notice or the contempt petition.",
    ),
    FieldSpec("contc_year", "CONTC year", _CASE, "year", extract=True),
    FieldSpec("wp_number", "W.P.(C) number", _CASE, "number", extract=True),
    FieldSpec("wp_year", "W.P.(C) year", _CASE, "year", extract=True),
    FieldSpec(
        "order_date",
        "Date of the order in the writ petition",
        _CASE,
        "date",
        extract=True,
        help="The order whose non-compliance the contempt case is about.",
    ),
    FieldSpec("petitioner_name", "Petitioner", _CASE, "text", extract=True),
    FieldSpec("petitioner_pronoun", "Petitioner is", _CASE, "choice", options=("he", "she")),
    FieldSpec(
        "relief_sought",
        "What the writ petition asked for",
        _CASE,
        "longtext",
        extract=True,
        paraphrase=True,
        help="Completes the sentence \u201c\u2026 filed W.P.(C) No. \u2026 before the "
        "Hon\u2019ble Court ___\u201d, for example \u201cfor issue of direction to sanction "
        "pension to the petitioner under the Orissa Aided Educational Institutions\u2019 "
        "Employees Retirement Benefit Rules, 1981\u201d.",
    ),
    FieldSpec(
        "retirement_date",
        "Date the petitioner retired",
        _CASE,
        "date",
        required=False,
        extract=True,
        help="Only if the case is about retirement benefits.",
    ),
    FieldSpec(
        "contemnor_caption",
        "Contemnor(s) as named in the cause title",
        _CASE,
        "longtext",
        help="One line per line of the title, for example \u201cSri A. "
        "Kumar, IAS,\u201d then \u201cCommissioner-cum-Secretary,\u201d.",
    ),
    FieldSpec(
        "contemnor_label",
        "Contemnor or Contemnors",
        _CASE,
        "choice",
        options=("Contemnor", "Contemnors"),
    ),
    FieldSpec(
        "opposite_party_number",
        "Deponent's opposite party number",
        _CASE,
        "number",
        required=False,
        help="For \u201cON BEHALF OF OPPOSITE PARTY No.1\u201d. Leave "
        "empty for \u201cON BEHALF OF OPPOSITE PARTY\u201d.",
    ),
    FieldSpec("wa_number", "W.A. number", _APPEAL, "number"),
    FieldSpec("wa_year", "W.A. year", _APPEAL, "year"),
    FieldSpec("wa_parties", "Parties in the writ appeal", _APPEAL, "text"),
    FieldSpec("annexure_label", "Annexure for the W.A. status report", _APPEAL, "text"),
    FieldSpec(
        "interim_order",
        "Stay or status-quo order in the writ appeal?",
        _APPEAL,
        "choice",
        options=("no", "yes"),
        help="Whether the Division Bench has stayed the order or directed status quo.",
    ),
    FieldSpec(
        "interim_order_date",
        "Date of the stay or status-quo order",
        _APPEAL,
        "date",
        required=False,
    ),
    FieldSpec(
        "interim_order_text",
        "The stay or status-quo direction, word for word",
        _APPEAL,
        "longtext",
        required=False,
    ),
    FieldSpec("deponent_name", "Name", _DEPONENT, "text", profile=True),
    FieldSpec("deponent_age", "Age (years)", _DEPONENT, "number", profile=True),
    FieldSpec(
        "deponent_relation",
        "S/o, D/o or W/o",
        _DEPONENT,
        "choice",
        options=("S/o", "D/o", "W/o"),
        profile=True,
    ),
    FieldSpec("deponent_parent", "Father's or husband's name", _DEPONENT, "text", profile=True),
    FieldSpec(
        "deponent_pronoun", "Deponent is", _DEPONENT, "choice", options=("he", "she"), profile=True
    ),
    FieldSpec("deponent_designation", "Designation", _DEPONENT, "text", profile=True),
    FieldSpec("deponent_department", "Department", _DEPONENT, "text", profile=True),
    FieldSpec("deponent_office", "Office", _DEPONENT, "text", profile=True),
    FieldSpec("deponent_address", "Address", _DEPONENT, "text", profile=True),
    FieldSpec("deponent_joined_on", "Joined this post on", _DEPONENT, "date", profile=True),
    FieldSpec(
        "deponent_joined_session",
        "Joined in the",
        _DEPONENT,
        "choice",
        options=("F.N.", "A.N."),
        profile=True,
        help="Forenoon or afternoon.",
    ),
)
SPECS = {spec.name: spec for spec in FIELDS}

# Values a new draft starts with when neither the order nor the officer's profile gives one.
DEFAULTS = {
    "petitioner_pronoun": "he",
    "contemnor_label": "Contemnor",
    "annexure_label": "A/1",
    "deponent_pronoun": "he",
    "deponent_relation": "S/o",
    "deponent_department": "Higher Education Department",
    "deponent_office": "Govt. of Odisha, Bhubaneswar",
    "deponent_address": "At.- Lokaseva Bhawan, Town/P.O.- Bhubaneswar, Dist.- Khurda",
    "deponent_joined_session": "F.N.",
}


def derived_defaults(facts: Facts) -> dict[str, FieldState]:
    """Defaults that depend on other facts, filled only while the field is still empty."""
    out: dict[str, FieldState] = {}
    petitioner, deponent = facts.value("petitioner_name"), facts.value("deponent_name")
    if petitioner and not facts.value("wa_parties"):
        out["wa_parties"] = FieldState(f"State of Odisha and another Vrs. {petitioner}", "default")
    if deponent and not facts.value("contemnor_caption"):
        out["contemnor_caption"] = FieldState(f"Sri {deponent}", "default")
    return out


# --- checks -----------------------------------------------------------------------------------

Severity = Literal["blocking", "warning", "info"]


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Severity
    message: str
    fields: tuple[str, ...] = ()


def _year(facts: Facts, name: str) -> int | None:
    value = facts.value(name)
    return int(value) if value and value.isdigit() else None


def _date(facts: Facts, name: str) -> date | None:
    value = facts.value(name)
    return parse_date(value) if value else None


def check(facts: Facts, *, today: date, profile_age_recorded: date | None = None) -> list[Issue]:
    """Everything that must be fixed before export (blocking) and what the officer should look
    at (warning). The date rules catch the errors found in the department's own drafts."""
    issues: list[Issue] = []
    for spec in FIELDS:
        state = facts.fields.get(spec.name)
        if spec.required and (state is None or not state.value):
            issues.append(Issue("missing", "blocking", f"{spec.label} is needed.", (spec.name,)))
        elif state is not None and state.value and state.status not in ACCEPTED:
            where = f" on page {state.page}" if state.page else ""
            issues.append(
                Issue(
                    "unconfirmed",
                    "blocking",
                    f"Check \u201c{spec.label}\u201d against the order{where} and confirm it.",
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

    order = _date(facts, "order_date")
    wp_year, contc_year, wa_year = (
        _year(facts, "wp_year"),
        _year(facts, "contc_year"),
        _year(facts, "wa_year"),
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
        year = _year(facts, name)
        if year and year > today.year:
            issues.append(
                Issue("year_in_future", "blocking", f"The {label} is in the future.", (name,))
            )

    if facts.value("interim_order") == "yes":
        interim = _date(facts, "interim_order_date")
        if interim is None:
            issues.append(
                Issue(
                    "missing",
                    "blocking",
                    "Date of the stay or status-quo order is needed.",
                    ("interim_order_date",),
                )
            )
        if not facts.value("interim_order_text"):
            issues.append(
                Issue(
                    "missing",
                    "blocking",
                    "The stay or status-quo direction is needed, word for word.",
                    ("interim_order_text",),
                )
            )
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

    retired = _date(facts, "retirement_date")
    if retired and retired > today:
        issues.append(
            Issue(
                "retired_in_future",
                "blocking",
                "The retirement date is in the future.",
                ("retirement_date",),
            )
        )
    joined = _date(facts, "deponent_joined_on")
    if joined and joined > today:
        issues.append(
            Issue(
                "joined_in_future",
                "blocking",
                "The deponent's joining date is in the future.",
                ("deponent_joined_on",),
            )
        )
    age = _year(facts, "deponent_age")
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
    issues.append(
        Issue(
            "index_pages",
            "info",
            "Fill in the page numbers in the index once the affidavit and the annexure are "
            "paginated.",
            (),
        )
    )
    return issues


def blocking(issues: Sequence[Issue]) -> bool:
    return any(issue.severity == "blocking" for issue in issues)


# --- rendering --------------------------------------------------------------------------------

Basis = Literal["knowledge", "records", "submission"]


def _v(facts: Facts, name: str) -> str:
    """A field's value, or a visible gap the preview shows and export never contains."""
    return facts.value(name) or f"[{SPECS[name].label}]"


def _ranges(numbers: Sequence[int]) -> str:
    """[1, 2, 3, 5] -> "01 to 03 and 05", as the department writes paragraph references."""
    groups: list[tuple[int, int]] = []
    for n in sorted(numbers):
        if groups and n == groups[-1][1] + 1:
            groups[-1] = (groups[-1][0], n)
        else:
            groups.append((n, n))
    parts = [f"{a:02d}" if a == b else f"{a:02d} to {b:02d}" for a, b in groups]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _cause_title(facts: Facts) -> list[Paragraph]:
    order = _v(facts, "order_date")
    blocks = [
        para(COURT, align="center", style="heading"),
        Paragraph(
            runs=(
                Run(
                    f"CONTC No. {_v(facts, 'contc_number')} of {_v(facts, 'contc_year')}",
                    bold=True,
                    italic=True,
                ),
            ),
            align="center",
            style="heading",
        ),
        Paragraph(
            runs=(
                Run(
                    f"(Arising out of order dtd.{order} passed in W.P.(C) No. "
                    f"{_v(facts, 'wp_number')} of {_v(facts, 'wp_year')})",
                    italic=True,
                ),
            ),
            align="center",
            style="caption",
        ),
        para(_v(facts, "petitioner_name"), align="left", style="caption", space_after=False),
        para("\u2026. Petitioner", align="right", style="caption"),
        para("-Versus-", align="center", style="caption"),
    ]
    caption = facts.value("contemnor_caption") or f"[{SPECS['contemnor_caption'].label}]"
    blocks += [
        para(line, align="left", style="caption", space_after=False)
        for line in caption.splitlines()
    ]
    blocks.append(para(f"\u2026. {_v(facts, 'contemnor_label')}", align="right", style="caption"))
    return blocks


def _title(text: str) -> Paragraph:
    return Paragraph(runs=(Run(text, bold=True, underline=True),), align="center", style="heading")


def _quote(directions: Sequence[str]) -> list[Paragraph]:
    out = []
    for i, text in enumerate(directions):
        opening = "\u201c" if i == 0 else ""
        closing = "\u201d" if i == len(directions) - 1 else ""
        out.append(Paragraph(runs=(Run(f"{opening}{text}{closing}", bold=True),), style="quote"))
    return out


def render(facts: Facts, *, today: date) -> CourtDocument:
    he = facts.value("petitioner_pronoun") or "he"
    dep_he = facts.value("deponent_pronoun") or "he"
    wp = f"{_v(facts, 'wp_number')} of {_v(facts, 'wp_year')}"
    wp_short = f"{_v(facts, 'wp_number')}/{_v(facts, 'wp_year')}"
    wa = f"{_v(facts, 'wa_number')}/{_v(facts, 'wa_year')}"
    order = _v(facts, "order_date")
    op = facts.value("opposite_party_number")
    party = f"OPPOSITE PARTY No.{op}" if op else "OPPOSITE PARTY."
    deponent = _v(facts, "deponent_name")

    numbered: list[tuple[Basis, list[Paragraph]]] = []

    def add(basis: Basis, text: str, *after: Paragraph) -> None:
        numbered.append((basis, [para(text), *after]))

    add(
        "knowledge",
        f"That, I have joined as {_v(facts, 'deponent_designation')} in the "
        f"{_v(facts, 'deponent_department')} on {_v(facts, 'deponent_joined_on')}. "
        f"({_v(facts, 'deponent_joined_session')}).",
    )
    add(
        "knowledge",
        "That, I have studied the contempt petition and understood the contents "
        "thereof. Therefore, I am competent to swear this affidavit in my official capacity.",
    )
    relief = _v(facts, "relief_sought").rstrip(". ")
    retired = facts.value("retirement_date")
    retirement = (
        (
            f" as {he} has retired from service since {retired} on attaining the age of "
            "superannuation"
        )
        if retired
        else ""
    )
    add(
        "records",
        f"That, the petitioner in the captioned contempt matter had earlier filed "
        f"W.P.(C) No. {wp} before the {HON} Court {relief}{retirement}.",
    )
    directions = [d.text for d in facts.directions] or ["[The court's observation and direction]"]
    add(
        "records",
        f"That, the {HON} Court by order dated {order} disposed of the writ petition "
        "with the following observation and direction:",
        *_quote(directions),
    )
    annexure = Paragraph(
        runs=(
            Run(
                f"The copy of the status report of W.A. No. {wa} is marked and annexed herewith as "
            ),
            Run(f"Annexure-{_v(facts, 'annexure_label')}", bold=True, underline=True),
            Run("."),
        ),
        indent_first=True,
    )
    add(
        "records",
        f"That after receipt of the kind orders of the {HON} Court and after due "
        f"examination of the kind orders as above, the State had preferred W.A. No. {wa} "
        f"({_v(facts, 'wa_parties')}) before this {HON} Court. The aforesaid writ appeal is "
        f"pending adjudication before the {HON} Court and the same is sub judice. The State "
        "Opposite Parties beg time till disposal of the W.A. for filing of compliance in respect "
        "of the kind orders passed in the writ petition depending on the final disposal of the "
        "writ appeal.",
        annexure,
    )
    if facts.value("interim_order") == "yes":
        text = facts.value("interim_order_text") or "[The stay or status-quo direction]"
        add(
            "records",
            f"That, the {HON} Division Bench by order dated "
            f"{_v(facts, 'interim_order_date')} passed in W.A. No. {wa} has directed as "
            "follows:",
            *_quote(text.splitlines()),
        )
    add(
        "submission",
        f"That, this deponent has highest regard to the kind orders of the {HON} "
        f"Court and holds His Lordship in high esteem. {dep_he.capitalize()} always takes "
        f"sincere steps for implementation of the kind orders of the {HON} Court and at no point "
        f"of time {dep_he} has flouted any such order passed by this {HON} Court. In the present "
        f"case in view of pendency of the writ appeal before this {HON} Court, some delay has "
        f"occurred in giving effect to the kind orders dtd.{order} passed in W.P.(C) "
        f"No.{wp_short}. The said delay is neither intentional nor deliberate rather the same is "
        "bonafide in the interest of justice. The Deponent begs unqualified apology for the "
        f"delay so caused in giving effect to the kind orders of the {HON} Court which may "
        "kindly be accepted in the interest of justice.",
    )
    add(
        "submission",
        "That, the present Deponent therefore, most humbly prays for time till "
        "disposal of writ appeal to produce full and final compliance report in the matter and "
        "seeks appropriate order(s)/direction(s) or any other order as this "
        f"{HON} Court may think just and proper looking to the facts of the case.",
    )

    by_basis: dict[Basis, list[int]] = {"knowledge": [], "records": [], "submission": []}
    for number, (basis, _) in enumerate(numbered, start=1):
        by_basis[basis].append(number)
    verification = (
        f"That, the statements made above in Paragraphs {_ranges(by_basis['knowledge'])} are "
        "true to the best of my knowledge and belief and those statements made in Paragraphs "
        f"{_ranges(by_basis['records'])} are true to my information derived from the records & "
        f"the statements made in Paragraphs {_ranges(by_basis['submission'])} are my submissions "
        f"to this {HON} Court. I believe the information to be true as per available official "
        "records."
    )

    blocks: list[Paragraph | Table | PageBreak] = [*_cause_title(facts)]
    blocks.append(_title(f"SHOW CAUSE AFFIDAVIT ON BEHALF OF {party}"))
    blocks.append(
        para(
            f"I, {deponent}, aged about {_v(facts, 'deponent_age')} years, "
            f"{_v(facts, 'deponent_relation')}- {_v(facts, 'deponent_parent')}, at present "
            "working as "
            f"{_v(facts, 'deponent_designation')}, {_v(facts, 'deponent_department')}, "
            f"{_v(facts, 'deponent_office')}, {_v(facts, 'deponent_address')} do hereby solemnly "
            "affirm and state as follows:",
            indent_first=True,
        )
    )
    number = 0
    for _, paragraphs in numbered:
        number += 1
        first, *rest = paragraphs
        blocks.append(Paragraph(runs=first.runs, number=number))
        blocks.extend(rest)
    blocks.append(Paragraph(runs=(Run(verification),), number=number + 1))

    def bold(text: str, align: Align = "left") -> Paragraph:
        return Paragraph(runs=(Run(text, bold=True),), align=align, space_after=False)

    blocks += [
        bold("Identified by:"),
        bold("DEPONENT", "right"),
        bold("Advocate, Bhubaneswar"),
        para(
            f"Solemnly affirmed before me by {deponent} who is identified before me by "
            "\u2026\u2026\u2026\u2026\u2026\u2026\u2026\u2026, Advocate, Bhubaneswar whom I "
            "personally know."
        ),
        para(f"This is ________ day of ________________, {today.year}."),
        bold("Bhubaneswar,"),
        bold("Date:"),
        bold("NOTARY PUBLIC, BHUBANESWAR", "right"),
        _title("C E R T I F I C A T E"),
        para("Certified that cartridge papers are not available.", align="center"),
        bold("CUTTACK"),
        bold("DATE"),
        bold("ADDL. GOVERNMENT ADVOCATE", "right"),
        PageBreak(),
        *_cause_title(facts),
        _title("I N D E X"),
        Table(
            rows=(
                ("Sl. No.", "Items", "Pages"),
                ("1.", f"Show Cause Affidavit by O.P.{f' No.{op}' if op else ''}", ""),
                (
                    "2.",
                    f"Annexure-{_v(facts, 'annexure_label')}\nCopy of the status report of "
                    f"W.A. No. {wa}",
                    "",
                ),
            ),
            widths=(1, 6, 1.5),
        ),
        bold("CUTTACK"),
        bold("DATE:"),
        bold("ADDL. GOVT. ADVOCATE", "right"),
    ]
    return CourtDocument(title=TITLE, blocks=tuple(blocks))


def file_name(facts: Facts) -> str:
    """No names in the file name: it travels in e-mails and download folders."""
    number, year = facts.value("contc_number"), facts.value("contc_year")
    case = f" CONTC {number} of {year}" if number and year else ""
    return f"Show cause affidavit{case}.docx"


def new_directions(found: Sequence[tuple[str, int | None, bool]]) -> list[Direction]:
    return [Direction(text=t, page=p, status="found" if ok else "check") for t, p, ok in found]
