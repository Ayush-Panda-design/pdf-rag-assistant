"""What the department's show-cause affidavits in contempt cases have in common: the fields, the
cause title, the deponent's opening, the verification clause, the notary block and the index.

Paragraphs are numbered here, and the verification clause's paragraph ranges are computed from
that numbering, so they can no longer disagree with the affidavit (the samples copied them
between files). Only obvious typing slips are corrected ("do here by", "is my submissions").
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

from app.drafting.document import (
    Align,
    Basis,
    Block,
    PageBreak,
    Paragraph,
    Part,
    Run,
    Table,
    para,
)
from app.drafting.edits import Edit, arrange, heading_of
from app.drafting.fields import Facts, FieldSpec, FieldState

COURT = "IN THE HON\u2019BLE HIGH COURT OF ORISSA, CUTTACK"
HON = "Hon\u2019ble"

CASE, APPEAL, DEPONENT = "The case", "The writ appeal", "The deponent"
INTERIM = ("interim_order", ("yes",))

CASE_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "contc_number",
        "CONTC number",
        CASE,
        "number",
        extract=True,
        help="The contempt case number, from the notice or the contempt petition.",
    ),
    FieldSpec("contc_year", "CONTC year", CASE, "year", extract=True),
    FieldSpec("wp_number", "W.P.(C) number", CASE, "number", extract=True),
    FieldSpec("wp_year", "W.P.(C) year", CASE, "year", extract=True),
    FieldSpec(
        "order_date",
        "Date of the order in the writ petition",
        CASE,
        "date",
        extract=True,
        help="The order whose non-compliance the contempt case is about.",
    ),
    FieldSpec("petitioner_name", "Petitioner", CASE, "text", extract=True),
    FieldSpec("petitioner_pronoun", "Petitioner is", CASE, "choice", options=("he", "she")),
    FieldSpec(
        "relief_sought",
        "What the writ petition asked for",
        CASE,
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
        CASE,
        "date",
        required=False,
        extract=True,
        help="Only if the case is about retirement benefits.",
    ),
    FieldSpec(
        "contemnor_caption",
        "Contemnor(s) as named in the cause title",
        CASE,
        "longtext",
        help="One line per line of the title, for example \u201cSri A. "
        "Kumar, IAS,\u201d then \u201cCommissioner-cum-Secretary,\u201d.",
    ),
    FieldSpec(
        "contemnor_label",
        "How the title describes them",
        CASE,
        "choice",
        options=(
            "Contemnor",
            "Contemnors",
            "Contemnors/Opposite Parties",
            "Opp. Party",
            "Opp. Parties",
        ),
    ),
    FieldSpec(
        "opposite_party_number",
        "Deponent's opposite party number",
        CASE,
        "number",
        required=False,
        help="For \u201cON BEHALF OF OPPOSITE PARTY No.1\u201d. Leave "
        "empty for \u201cON BEHALF OF OPPOSITE PARTY\u201d.",
    ),
)
APPEAL_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("wa_number", "W.A. number", APPEAL, "number"),
    FieldSpec("wa_year", "W.A. year", APPEAL, "year"),
    FieldSpec("wa_parties", "Parties in the writ appeal", APPEAL, "text"),
    FieldSpec("annexure_label", "Annexure for the W.A. status report", APPEAL, "text"),
)
INTERIM_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec(
        "interim_order",
        "Stay or status-quo order in the writ appeal?",
        APPEAL,
        "choice",
        options=("no", "yes"),
        help="Whether the Division Bench has stayed the order or directed status quo.",
    ),
    FieldSpec(
        "interim_order_date",
        "Date of the stay or status-quo order",
        APPEAL,
        "date",
        only_if=INTERIM,
    ),
    FieldSpec(
        "interim_order_text",
        "The stay or status-quo direction (word for word)",
        APPEAL,
        "longtext",
        only_if=INTERIM,
    ),
)
DEPONENT_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("deponent_name", "Name", DEPONENT, "text", profile=True),
    FieldSpec("deponent_age", "Age (years)", DEPONENT, "number", profile=True),
    FieldSpec(
        "deponent_relation",
        "S/o, D/o or W/o",
        DEPONENT,
        "choice",
        options=("S/o", "D/o", "W/o"),
        profile=True,
    ),
    FieldSpec("deponent_parent", "Father's or husband's name", DEPONENT, "text", profile=True),
    FieldSpec(
        "deponent_pronoun", "Deponent is", DEPONENT, "choice", options=("he", "she"), profile=True
    ),
    FieldSpec("deponent_designation", "Designation", DEPONENT, "text", profile=True),
    FieldSpec("deponent_department", "Department", DEPONENT, "text", profile=True),
    FieldSpec("deponent_office", "Office", DEPONENT, "text", profile=True),
    FieldSpec("deponent_address", "Address", DEPONENT, "text", profile=True),
    FieldSpec("deponent_joined_on", "Joined this post on", DEPONENT, "date", profile=True),
    FieldSpec(
        "deponent_joined_session",
        "Joined in the",
        DEPONENT,
        "choice",
        options=("F.N.", "A.N."),
        profile=True,
        help="Forenoon or afternoon.",
    ),
)
_LABELS = {
    s.name: s.label for s in (*CASE_FIELDS, *APPEAL_FIELDS, *INTERIM_FIELDS, *DEPONENT_FIELDS)
}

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


# --- rendering --------------------------------------------------------------------------------


def value_of(facts: Facts, name: str, labels: Mapping[str, str] = _LABELS) -> str:
    """A field's value, or a visible gap the preview shows and export never contains."""
    return facts.value(name) or f"[{labels[name]}]"


def ranges(numbers: Sequence[int]) -> str:
    """[1, 2, 3, 5] -> "01 to 03 and 05", as the department writes paragraph references."""
    groups: list[tuple[int, int]] = []
    for n in sorted(numbers):
        if groups and n == groups[-1][1] + 1:
            groups[-1] = (groups[-1][0], n)
        else:
            groups.append((n, n))
    parts = [f"{a:02d}" if a == b else f"{a:02d} to {b:02d}" for a, b in groups]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def cause_title(facts: Facts, court: str = COURT) -> list[Paragraph]:
    order = value_of(facts, "order_date")
    blocks = [
        para(court, align="center", style="heading"),
        Paragraph(
            runs=(
                Run(
                    f"CONTC No. {value_of(facts, 'contc_number')} of "
                    f"{value_of(facts, 'contc_year')}",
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
                    f"{value_of(facts, 'wp_number')} of {value_of(facts, 'wp_year')})",
                    italic=True,
                ),
            ),
            align="center",
            style="caption",
        ),
        para(value_of(facts, "petitioner_name"), align="left", style="caption", space_after=False),
        para("\u2026. Petitioner", align="right", style="caption"),
        para("-Versus-", align="center", style="caption"),
    ]
    caption = facts.value("contemnor_caption") or f"[{_LABELS['contemnor_caption']}]"
    blocks += [
        para(line, align="left", style="caption", space_after=False)
        for line in caption.splitlines()
    ]
    blocks.append(
        para(f"\u2026. {value_of(facts, 'contemnor_label')}", align="right", style="caption")
    )
    return blocks


def title(text: str) -> Paragraph:
    return Paragraph(runs=(Run(text, bold=True, underline=True),), align="center", style="heading")


def quote(directions: Sequence[str]) -> list[Paragraph]:
    out = []
    for i, text in enumerate(directions):
        opening = "\u201c" if i == 0 else ""
        closing = "\u201d" if i == len(directions) - 1 else ""
        out.append(Paragraph(runs=(Run(f"{opening}{text}{closing}", bold=True),), style="quote"))
    return out


@dataclass
class Statements:
    """The affidavit's numbered paragraphs, each with what the deponent swears it on."""

    edits: Sequence[Edit] = ()  # the officer's changes to the format
    items: list[Part] = field(default_factory=list)

    def add(self, key: str, basis: Basis, text: str, *after: Paragraph) -> None:
        self.items.append(Part(key, (para(text), *after), basis=basis))

    @property
    def parts(self) -> list[Part]:
        return arrange(self.items, self.edits)

    def verification(self) -> str:
        clauses: list[str] = []
        for basis, joined, sworn in (
            (
                "knowledge",
                " and those statements made in Paragraphs ",
                "true to the best of my knowledge and belief",
            ),
            (
                "records",
                " and those statements made in Paragraphs ",
                "true to my information derived from the records",
            ),
            (
                "submission",
                " & the statements made in Paragraphs ",
                f"my submissions to this {HON} Court",
            ),
        ):
            numbers = [n for n, part in enumerate(self.parts, start=1) if part.basis == basis]
            if numbers:  # an officer may have removed every paragraph of one kind
                lead = joined if clauses else "That, the statements made above in Paragraphs "
                clauses.append(f"{lead}{ranges(numbers)} are {sworn}")
        return (
            f"{''.join(clauses)}. I believe the information to be true as per available official "
            "records."
        )

    def blocks(self) -> list[Paragraph]:
        out: list[Paragraph] = []
        parts = self.parts
        for number, part in enumerate(parts, start=1):
            first, *rest = part.blocks
            out += [*heading_of(part), Paragraph(runs=first.runs, number=number), *rest]
        if parts:
            out.append(Paragraph(runs=(Run(self.verification()),), number=len(parts) + 1))
        return out


def add_introduction(statements: Statements, facts: Facts, *, order_apart: bool = True) -> None:
    """The paragraphs every affidavit opens with: who swears it, the petition and the order. Some
    of the department's formats give the order its own paragraph, others do not (`order_apart`)."""
    statements.add(
        "joined",
        "knowledge",
        f"That, I have joined as {value_of(facts, 'deponent_designation')} in the "
        f"{value_of(facts, 'deponent_department')} on {value_of(facts, 'deponent_joined_on')}. "
        f"({value_of(facts, 'deponent_joined_session')}).",
    )
    statements.add(
        "studied",
        "knowledge",
        "That, I have studied the contempt petition and understood the contents "
        "thereof. Therefore, I am competent to swear this affidavit in my official capacity.",
    )
    he = facts.value("petitioner_pronoun") or "he"
    retired = facts.value("retirement_date")
    retirement = (
        f" as {he} has retired from service since {retired} on attaining the age of superannuation"
        if retired
        else ""
    )
    petition = (
        f"That, the petitioner in the captioned contempt matter had earlier filed "
        f"W.P.(C) No. {value_of(facts, 'wp_number')} of {value_of(facts, 'wp_year')} before the "
        f"{HON} Court {_relief(facts)}{retirement}."
    )
    order = (
        f"{HON} Court by order dated {value_of(facts, 'order_date')} disposed of the "
        "writ petition with the following observation and direction:"
    )
    direction = quote(
        [d.text for d in facts.directions] or ["[The court's observation and direction]"]
    )
    if order_apart:
        statements.add("petition", "records", petition)
        statements.add("court_order", "records", f"That, the {order}", *direction)
    else:
        statements.add("petition", "records", f"{petition} The {order}", *direction)


def add_interim_order(statements: Statements, facts: Facts, wa: str) -> None:
    if facts.value("interim_order") != "yes":
        return
    text = facts.value("interim_order_text") or "[The stay or status-quo direction]"
    statements.add(
        "interim_order",
        "records",
        f"That, the {HON} Division Bench by order dated "
        f"{value_of(facts, 'interim_order_date')} passed in W.A. No. {wa} has directed as "
        "follows:",
        *quote(text.splitlines()),
    )


def annexure_line(before: str, facts: Facts, after: str = ".") -> Paragraph:
    label = f"Annexure-{value_of(facts, 'annexure_label')}"
    return Paragraph(
        runs=(Run(before), Run(label, bold=True, underline=True), Run(after)), indent_first=True
    )


def regard(facts: Facts, reason: str) -> str:
    """The deponent's respect for the court and apology, around the reason for the delay."""
    he = facts.value("deponent_pronoun") or "he"
    return (
        f"That, this deponent has highest regard to the kind orders of the {HON} "
        f"Court and holds His Lordship in high esteem. {he.capitalize()} always takes "
        f"sincere steps for implementation of the kind orders of the {HON} Court and at no point "
        f"of time {he} has flouted any such order passed by this {HON} Court. In the present "
        f"case in view of {reason} The said delay is neither intentional nor deliberate rather "
        "the same is bonafide in the interest of justice. The Deponent begs unqualified apology "
        f"for the delay so caused in giving effect to the kind orders of the {HON} Court which "
        "may kindly be accepted in the interest of justice."
    )


def _bold(text: str, align: Align = "left") -> Paragraph:
    return Paragraph(runs=(Run(text, bold=True),), align=align, space_after=False)


def layout(
    facts: Facts,
    statements: Statements,
    *,
    annexure: str,
    today: date,
    court: str = COURT,
    notary: str = "BHUBANESWAR",
    index_first: bool = False,
) -> tuple[Block, ...]:
    """The whole affidavit. Some of the department's formats put the index page first."""
    op = facts.value("opposite_party_number")
    party = f"OPPOSITE PARTY No.{op}" if op else "OPPOSITE PARTY."
    by = "filed by the" if index_first else "by"
    deponent = value_of(facts, "deponent_name")
    body: list[Block] = [
        *cause_title(facts, court),
        title(f"SHOW CAUSE AFFIDAVIT ON BEHALF OF {party}"),
        para(
            f"I, {deponent}, aged about {value_of(facts, 'deponent_age')} years, "
            f"{value_of(facts, 'deponent_relation')}- {value_of(facts, 'deponent_parent')}, at "
            f"present working as {value_of(facts, 'deponent_designation')}, "
            f"{value_of(facts, 'deponent_department')}, {value_of(facts, 'deponent_office')}, "
            f"{value_of(facts, 'deponent_address')} do hereby solemnly affirm and state as "
            "follows:",
            indent_first=True,
        ),
        *statements.blocks(),
        _bold("Identified by:"),
        _bold("DEPONENT", "right"),
        _bold("Advocate, Bhubaneswar"),
        para(
            f"Solemnly affirmed before me by {deponent} who is identified before me by "
            "\u2026\u2026\u2026\u2026\u2026\u2026\u2026\u2026, Advocate, Bhubaneswar whom I "
            "personally know."
        ),
        para(f"This is ________ day of ________________, {today.year}."),
        _bold("Bhubaneswar,"),
        _bold("Date:"),
        _bold(f"NOTARY PUBLIC, {notary}", "right"),
        title("C E R T I F I C A T E"),
        para("Certified that cartridge papers are not available.", align="center"),
        _bold("CUTTACK"),
        _bold("DATE"),
        _bold("ADDL. GOVERNMENT ADVOCATE", "right"),
    ]
    index: list[Block] = [
        *cause_title(facts, court),
        title("I N D E X"),
        Table(
            rows=(
                ("Sl. No.", "Items", "Pages"),
                ("1.", f"Show Cause Affidavit {by} O.P.{f' No.{op}' if op else ''}", ""),
                ("2.", f"Annexure-{value_of(facts, 'annexure_label')}\n{annexure}", ""),
            ),
            widths=(1, 6, 1.5),
        ),
        _bold("CUTTACK"),
        _bold("DATE:"),
        _bold("ADDL. GOVT. ADVOCATE", "right"),
    ]
    first, second = (index, body) if index_first else (body, index)
    return (*first, PageBreak(), *second)


def file_name(facts: Facts) -> str:
    """No names in the file name: it travels in e-mails and download folders."""
    number, year = facts.value("contc_number"), facts.value("contc_year")
    case = f" CONTC {number} of {year}" if number and year else ""
    return f"Show cause affidavit{case}.docx"


def _relief(facts: Facts) -> str:
    """What the petition asked for, after "had filed ... before the Court"."""
    text = value_of(facts, "relief_sought").rstrip(". ")
    joined = re.match(
        r"(?:for|to|with|seeking|praying|challenging|against|\[)", text, re.IGNORECASE
    )
    return text if joined else f"for {text}"
