"""Template: speaking order passed when the High Court has directed the department to consider a
claim. The layout and wording are the department's own, from its draft speaking order.

The officer decides; the app never does. The outcome has no default, the usual reasons are only
offered and must be confirmed, and an order that allows or rejects the claim needs the officer's
own words, because the department's sample covers only a claim deferred for a pending appeal.
"""

import re
from collections.abc import Sequence
from dataclasses import replace
from datetime import date

from app.drafting.affidavit import CASE_FIELDS, quote
from app.drafting.checks import (
    Issue,
    check_dates,
    check_fields,
    check_reading,
    date_of,
    year_of,
)
from app.drafting.document import Block, CourtDocument, Paragraph, Part, Run, line_key, para
from app.drafting.edits import arrange, heading_of
from app.drafting.fields import Facts, FieldSpec, FieldState
from app.drafting.rules import Rule
from app.drafting.word import PageStyle

TEMPLATE_ID = "speaking_order"
TEMPLATE_VERSION = 1
TITLE = "Speaking order: claim considered on the High Court's direction"
WHEN = (
    "The High Court has directed the department to consider or decide the petitioner's claim. "
    "Records the direction, your reasons and your decision."
)
PAGE_STYLE = PageStyle(
    size_pt=12,
    side_margin_cm=2.54,
    bottom_margin_cm=2.5,
    font="Trebuchet MS",
    heading_font="Arial",
    heading_size_pt=14,
)
HON = "Hon\u2019ble"

PETITION, REASONS, ORDER = "The petition", "Reasons and decision", "The order and its copies"
DEFERRED, ALLOWED, REJECTED = (
    "Deferred until the writ appeal is decided",
    "Claim allowed",
    "Claim rejected",
)
# "We are rejecting the claim", "the department allows his claim".
_WE = r"\b(?:we|i|department|government|govt)\b[^.?!\n]{0,40}\b"
_DECIDED = tuple(
    (option, re.compile(_WE + verb + r"\w*[^.?!\n]{0,40}\b(?:claim|request)", re.IGNORECASE))
    for option, verb in ((ALLOWED, "(?<!not )(?:allow|accept)"), (REJECTED, "(?:reject|refus)"))
)
_IF_DEFERRED = ("decision", (DEFERRED,))
_IF_DECIDED = ("decision", (ALLOWED, REJECTED))
_CASE = {spec.name: spec for spec in CASE_FIELDS}

FIELDS: tuple[FieldSpec, ...] = (
    _CASE["wp_number"],
    _CASE["wp_year"],
    FieldSpec(
        "order_date",
        "Date of the court's order",
        _CASE["order_date"].group,
        "date",
        extract=True,
        help="The order that directs the department to consider the claim.",
    ),
    _CASE["petitioner_name"],
    _CASE["petitioner_pronoun"],
    FieldSpec(
        "relief_sought",
        "What the writ petition asked for",
        _CASE["relief_sought"].group,
        "longtext",
        extract=True,
        paraphrase=True,
        help="Completes the sentence \u201cThe petitioner seeks ___\u201d. \u201cfor issue of "
        "direction to \u2026\u201d is written as \u201ca direction to \u2026\u201d.",
    ),
    FieldSpec(
        "petitioner_post",
        "Petitioner's post",
        PETITION,
        "text",
        extract=True,
        help="For example Head Clerk.",
    ),
    FieldSpec(
        "petitioner_retired",
        "Has the petitioner retired?",
        PETITION,
        "choice",
        options=("yes", "no"),
    ),
    FieldSpec("institution", "College or school", PETITION, "text"),
    FieldSpec(
        "institution_address",
        "Its address",
        PETITION,
        "text",
        help="For example At/PO - \u2026, Via - \u2026, District - \u2026",
    ),
    FieldSpec(
        "approval_order",
        "Order under which the post was approved",
        PETITION,
        "text",
        required=False,
        help="For example Orissa (Non-Government Colleges, Junior Colleges and Higher Secondary "
        "Schools) Grant-in-aid Order, 2008.",
    ),
    FieldSpec(
        "reasons",
        "Reasons, one numbered paragraph per line",
        REASONS,
        "longtext",
        help="The app fills in only laws the rule book holds. Keep what is "
        "true of this case, say how each rule applies to the petitioner, and answer every point "
        "the court asked to be considered.",
        max_chars=12000,
    ),
    FieldSpec(
        "decision",
        "Your decision",
        REASONS,
        "choice",
        options=(DEFERRED, ALLOWED, REJECTED),
        help="The officer's decision. The app does not suggest one.",
    ),
    FieldSpec(
        "decision_text",
        "The decision, in your words",
        REASONS,
        "longtext",
        only_if=_IF_DECIDED,
        help="What is decided and what will be done, one paragraph per line.",
        max_chars=6000,
    ),
    FieldSpec(
        "related_case",
        "Order under appeal: the case",
        REASONS,
        "text",
        only_if=_IF_DEFERRED,
        help="For example W.P.(C) No. 12345/2023 and related cases.",
    ),
    FieldSpec(
        "related_order_date", "Order under appeal: its date", REASONS, "date", only_if=_IF_DEFERRED
    ),
    FieldSpec("related_wa_number", "W.A. number", REASONS, "number", only_if=_IF_DEFERRED),
    FieldSpec("related_wa_year", "W.A. year", REASONS, "year", only_if=_IF_DEFERRED),
    FieldSpec(
        "file_number",
        "File number",
        ORDER,
        "text",
        help="As in OSWAS, for example HE-GIA 1-CASE-0000-2024.",
    ),
    FieldSpec("department_heading", "Department, as in the heading", ORDER, "text"),
    FieldSpec("signatory", "Who signs the order", ORDER, "text"),
    FieldSpec("copy_signatory", "Who signs the copies", ORDER, "text"),
    FieldSpec("institution_head", "Copy to the head of the institution", ORDER, "text"),
    FieldSpec(
        "petitioner_address",
        "Petitioner's parentage and address, for the copy",
        ORDER,
        "text",
        help="For example Son of \u2026, At/PO - \u2026, District - \u2026, Pin - \u2026",
    ),
)
SPECS = {spec.name: spec for spec in FIELDS}
DEFAULTS = {
    "petitioner_pronoun": "he",
    "department_heading": "DEPARTMENT OF HIGHER EDUCATION",
    "signatory": "Director, Higher Education",
    "copy_signatory": "Under Secretary to Government",
    "institution_head": "Principal",
}
# Offered to the officer, who must confirm or correct it before the order can be downloaded.
PROPOSED = ("reasons",)
OWN_POINTS = "reasons"  # the officer's own reasons and points are lines of this field
# The department's reasons in pension claims from Block Grant colleges, and the laws they rest on.
USUAL_LAWS = (
    "Aided Educational Institutions' Employees Retirement Benefit Rules, 1981",
    "Non-Government Colleges etc. Grant-in-Aid Order, 1994 [Repealed]",
)
_USUAL_REASONS = (
    "To comply with the direction of the Hon\u2019ble High Court, the matter has been "
    "reviewed. It has been determined that the rules applicable to employees of aided colleges "
    "under the 1994 Grant-in-Aid Order\u2014specifically those who are part of a common cadre and "
    "receive grants under the Direct Payment System\u2014are not automatically applicable to "
    "employees of aided colleges governed by subsequent Grant-in-Aid orders (Block Grant). This "
    "distinction holds unless the State Government issues a specific notification to that "
    "effect.\n"
    "A straightforward reading of Rule 3 of the Odisha Aided Educational Institutions Employees "
    "Retirement Benefit Rules, 1981, indicates that the benefits provided under these rules apply "
    "to both teaching and non-teaching staff of all recognized non-government educational "
    "institutions that fall under the Direct Payment System and are fully funded by the "
    "Government. The proviso to Rule 3 grants the Government the authority to issue general or "
    "special orders regarding the applicability of these rules to specific categories of "
    "institutions and their staff. However, as of now, the Government has not issued any such "
    "orders to include employees of non-government aided colleges operating under the Block Grant "
    "Scheme. It is important to note that the Direct Payment System specifically pertains to "
    "employees of aided educational institutions that receive full salary cost as grant-in-aid."
)
# A rule book cannot show that nothing else was ever ordered.
_NOT_IN_RULES = "the Government has not issued any such orders"
_REVIEWED = (
    "To comply with the direction of the Hon\u2019ble High Court, the matter has been reviewed "
    "with reference to the rules that govern the claim."
)


def proposed(rules: Sequence[Rule]) -> dict[str, str]:
    """The rules found for this claim, one paragraph each, after the department's usual reasons
    where they fit. Without a rule the reasons stay empty: a rule is never stated that the rule
    book does not hold."""
    usual = any(r.origin == "usual" for r in rules) and {r.law for r in rules} >= set(USUAL_LAWS)
    stated = [r.sentence() for r in rules if r.origin == "claim"]
    if not usual and not stated:
        return {}
    return {"reasons": "\n".join([_USUAL_REASONS if usual else _REVIEWED, *stated])}


def derived_defaults(facts: Facts) -> dict[str, FieldState]:
    """What need not be asked again: that the petitioner has retired, when the order gives the
    date, and the decision, when the officer already gave it in the chat. They confirm both."""
    known: dict[str, FieldState] = {}
    retired = facts.fields.get("retirement_date")
    if retired and retired.value and not facts.value("petitioner_retired"):
        known["petitioner_retired"] = replace(retired, value="yes", status="check")
    said = [option for option, words in _DECIDED if words.search(facts.told)]
    if not facts.value("decision") and len(said) == 1:
        known["decision"] = FieldState(said[0], "check")
    return known


def check(facts: Facts, *, today: date, profile_age_recorded: date | None = None) -> list[Issue]:
    issues = [*check_fields(FIELDS, facts), *check_dates(facts, today=today)]
    if facts.value("decision") == DEFERRED:
        appealed, wa_year = date_of(facts, "related_order_date"), year_of(facts, "related_wa_year")
        if appealed and appealed > today:
            issues.append(
                Issue(
                    "related_order_in_future",
                    "blocking",
                    "The date of the order under appeal is in the future.",
                    ("related_order_date",),
                )
            )
        if wa_year and wa_year > today.year:
            issues.append(
                Issue(
                    "year_in_future",
                    "blocking",
                    "The W.A. year is in the future.",
                    ("related_wa_year",),
                )
            )
        if appealed and wa_year and wa_year < appealed.year:
            issues.append(
                Issue(
                    "appeal_before_order",
                    "blocking",
                    f"The writ appeal is of {wa_year}, before the order it appeals "
                    f"({appealed:%d.%m.%Y}).",
                    ("related_wa_year", "related_order_date"),
                )
            )
        issues.append(
            Issue(
                "decision_deferred",
                "warning",
                "This order does not decide the claim. If the court gave a time limit, a pending "
                "appeal without a stay does not by itself excuse non-compliance (Finance "
                "Department circular 28040). Consider legal advice first.",
                ("decision",),
            )
        )
    if _NOT_IN_RULES in (facts.value("reasons") or ""):
        issues.append(
            Issue(
                "not_in_rules",
                "warning",
                f"The reasons say that \u201c{_NOT_IN_RULES}\u201d. The manual cannot show this: "
                "check that no such order has been issued since.",
                ("reasons",),
            )
        )
    return [*issues, *check_reading(facts)]


_DIRECTION = re.compile(
    r"^(?:for|seeking) (?:the )?(?:issue|issuance) of (?:a )?directions?\b", re.IGNORECASE
)


def _sought(relief: str) -> str:
    """ "for issue of direction to pay" -> "a direction to pay", after "He seeks"."""
    text = _DIRECTION.sub("a direction", relief.rstrip(". "))
    return re.sub(r"^(?:for|seeking|praying for) ", "", text, flags=re.IGNORECASE)


def render(facts: Facts, *, today: date) -> CourtDocument:
    def v(name: str) -> str:
        return facts.value(name) or f"[{SPECS[name].label}]"

    wp = f"{v('wp_number')}/{v('wp_year')}"
    he = (facts.value("petitioner_pronoun") or "he").capitalize()
    place = f"{v('institution')}, {v('institution_address')}"
    blocks: list[Block] = [
        para("GOVERNMENT OF ODISHA", align="center", style="heading", space_after=False),
        para(v("department_heading"), align="center", style="heading"),
        Paragraph(runs=(Run("ORDER", bold=True, underline=True),), align="center", style="heading"),
        para(f"{v('file_number')} /HE., Dated ________________ {today.year}", align="left"),
    ]
    parts: list[Part] = []

    def numbered(key: str, text: str, *after: Paragraph) -> None:
        parts.append(Part(key, (para(text), *after)))

    def plain(key: str, text: str) -> None:
        parts.append(Part(key, (para(text, indent_first=True),), numbered=False))

    numbered(
        "petition",
        f"The petitioner, {v('petitioner_name')}, {v('petitioner_post')}, from {place}, has filed "
        f"writ petition W.P.(C) No. {wp}. {he} seeks {_sought(v('relief_sought'))}.",
    )
    numbered(
        "court_order",
        f"The {HON} High Court disposed of the writ petition by Order dated {v('order_date')}, "
        "with the following observations.",
        *quote([d.text for d in facts.directions] or ["[The court's direction]"]),
    )
    if facts.value("approval_order"):
        numbered(
            "approval",
            "The petitioner\u2019s post was approved in accordance with the "
            f"{v('approval_order').rstrip('.')}.",
        )
    for i, reason in enumerate(v("reasons").splitlines()):
        numbered(line_key("reasons", i), reason)

    if facts.value("decision") == DEFERRED:
        numbered(
            "appeal",
            f"That, the order of the {HON} High Court dated {v('related_order_date')}, passed in "
            f"{v('related_case')}, has been challenged by the State Government in the Division "
            f"Bench under W.A. No. {v('related_wa_number')}/{v('related_wa_year')}, which is "
            "currently pending adjudication.",
        )
        plain(
            "deferred",
            "In view of the afore-mentioned facts, as the claim of the petitioner is yet to be "
            f"decided by the {HON} Division Bench, presently the State Government has hardly any "
            "scope to take a final decision in this matter till finalization of the above "
            "referred Writ Appeal.",
        )
        plain(
            "after_appeal",
            "The petitioner\u2019s claim can only be addressed after the disposal of the Writ "
            "Appeal(s) filed by the State, which are currently pending in the higher forum.",
        )
    elif facts.value("decision"):
        for i, line in enumerate(v("decision_text").splitlines()):
            plain(line_key("decision_text", i), line)
    else:
        parts.append(
            Part(
                "undecided",
                (para(f"[{SPECS['decision'].label}]", indent_first=True),),
                numbered=False,
                fixed=True,
            )
        )
    plain(
        "complied",
        f"The direction of the {HON} Court has been accordingly complied with to the extent "
        "stated above.",
    )
    plain("inform", "All concerned may be informed accordingly.")
    signed = para(v("signatory"), align="right")
    parts.append(Part("signatory", (signed,), numbered=False, fixed=True))

    def memo(key: str, text: str) -> None:
        number = f"Memo No. ____________ /HE., Dated ________________ {today.year}"
        copy = (
            para(number, align="left"),
            para(text, indent_first=True),
            para(v("copy_signatory"), align="right"),
        )
        parts.append(Part(key, copy, numbered=False, main=1))

    retired = "Retired " if facts.value("petitioner_retired") == "yes" else ""
    memo(
        "copy_petitioner",
        f"Copy forwarded to the {v('institution_head')}, {place} / {v('petitioner_name')}, "
        f"{retired}{v('petitioner_post')}, {v('petitioner_address')} for information.",
    )
    memo(
        "copy_advocate_general",
        "Copy forwarded to the Advocate General, Odisha, Cuttack / Registrar, Judicial, Odisha "
        "High Court, Cuttack for information and necessary action with reference to W.P.(C) No. "
        f"{wp}.",
    )
    body = arrange(parts, facts.edits)
    count = 0
    for part in body:
        blocks += heading_of(part)
        first, *rest = part.blocks
        if part.numbered:
            count += 1
            first = replace(first, runs=(Run(f"({count}) ", bold=True), *first.runs))
        blocks += [first, *rest]
    return CourtDocument(title=TITLE, blocks=tuple(blocks), parts=body)


def file_name(facts: Facts) -> str:
    """No names in the file name: it travels in e-mails and download folders."""
    number, year = facts.value("wp_number"), facts.value("wp_year")
    return f"Speaking order{f' WPC {number} of {year}' if number and year else ''}.docx"
