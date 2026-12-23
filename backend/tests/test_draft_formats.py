"""The department's formats beyond the plain "writ appeal pending" affidavit: their wording, the
checks that stop an officer swearing to something untrue, and what every format must provide.
No database and no model. All names and case numbers are invented."""

import io
import typing
from datetime import date
from typing import Any

import pytest
from docx import Document as open_docx

from app.drafting import show_cause_rules, show_cause_set_aside, speaking_order
from app.drafting.checks import blocking
from app.drafting.fields import Direction, Facts, FieldState, clean_value
from app.drafting.intake import facts_in_request
from app.drafting.templates import EXTRACT_SPECS, PROFILE_SPECS, TEMPLATES
from app.drafting.word import to_docx
from app.prompt import ExtractField, PickedFormat
from tests.test_drafting import COMPLETE

TODAY = date(2024, 12, 2)
APPEAL_ORDER = (
    "6. This Court while setting aside the impugned order remands the writ petition to the "
    "learned Single Judge.\n7. Till such time, the status quo shall be maintained by the parties."
)
THREE_LAWS = (
    "Orissa Education (Leave of Teachers and other Members of the Staff of Aided Educational "
    "Institutions) Rules, 1977\n"
    "Orissa Aided Educational Institutions\u2019 Employees Retirement Benefit Rules, 1981\n"
    "Orissa Aided Educational Institutions General Provident Funds Rules, 1983"
)
REASONS = (
    "The rules for colleges under the 1994 Grant-in-Aid Order do not apply to colleges under a "
    "later order (Block Grant).\nRule 3 of the Example Retirement Benefit Rules, 1981 covers the "
    "Direct Payment System."
)
EXTRA: dict[str, dict[str, str]] = {
    "show_cause_wa_pending": {},
    "show_cause_wa_pending_rules": {"rules_relied_on": THREE_LAWS},
    "show_cause_order_set_aside": {
        "wa_order_date": "08.08.2024",
        "wa_order_text": APPEAL_ORDER,
        "wa_counter_directed": "yes",
        "wa_expeditious": "yes",
        "wa_status_quo": "yes",
        "wp_still_pending": "yes",
    },
    "speaking_order": {
        "reasons": REASONS,
        "petitioner_post": "Head Clerk",
        "petitioner_retired": "yes",
        "institution": "Example College, Exampur",
        "institution_address": "At/PO - Exampur, District - Jajpur",
        "decision": speaking_order.DEFERRED,
        "related_case": "W.P.(C) No. 11111/2023 and related cases",
        "related_order_date": "12.01.2024",
        "related_wa_number": "2002",
        "related_wa_year": "2024",
        "file_number": "HE-GIA 1-CASE-0000-2024",
        "petitioner_address": "Son of Bijay Behera, At/PO - Exampur",
    },
}
DIRECTIONS = (Direction("5. The claim shall be considered within four months.", 2, "found"),)


def facts(template: str, **overrides: str | None) -> Facts:
    module = TEMPLATES[template]
    values = {**module.DEFAULTS, **COMPLETE, **EXTRA[template], **overrides}
    built = Facts(
        fields={
            k: FieldState(clean_value(module.SPECS[k], v), "entered")
            for k, v in values.items()
            if v is not None and k in module.SPECS
        },
        directions=DIRECTIONS,
    )
    return built.with_fields(module.derived_defaults(built))


def text_of(template: str, **overrides: str | None) -> str:
    text: str = TEMPLATES[template].render(facts(template, **overrides), today=TODAY).plain_text()
    return text


def codes(template: str, severity: str = "blocking", **overrides: str | None) -> set[str]:
    issues = TEMPLATES[template].check(facts(template, **overrides), today=TODAY)
    return {i.code for i in issues if i.severity == severity}


# --- what every format must provide ----------------------------------------------------------


def test_a_petitioner_whose_retirement_date_the_order_gives_is_not_asked_about_it() -> None:
    dated = FieldState("31.05.2022", "found", 1, "retired on 31.05.2022 as a Lecturer")
    known = speaking_order.derived_defaults(Facts(fields={"retirement_date": dated}))
    assert known == {"petitioner_retired": FieldState("yes", "check", 1, dated.quote)}
    entered = Facts(fields={"retirement_date": dated, "petitioner_retired": FieldState("no")})
    assert speaking_order.derived_defaults(entered) == {}


@pytest.mark.parametrize(
    ("told", "decision"),
    [
        ("write the order, we are rejecting the claim", speaking_order.REJECTED),
        ("The department allows his claim.", speaking_order.ALLOWED),
        ("he says his claim was rejected", None),
        ("we reject the claim for arrears but allow the claim for pension", None),
    ],
)
def test_a_decision_given_in_the_chat_is_filled_in_to_confirm(
    told: str, decision: str | None
) -> None:
    found = speaking_order.derived_defaults(Facts(told=told)).get("decision")
    assert (found and (found.value, found.status)) == (decision and (decision, "check"))


@pytest.mark.parametrize("template", TEMPLATES)
def test_a_complete_draft_of_every_format_can_be_downloaded(template: str) -> None:
    module: Any = TEMPLATES[template]
    complete = facts(template)
    assert not blocking(module.check(complete, today=TODAY))
    assert "[" not in text_of(template)  # no gaps left
    doc = open_docx(io.BytesIO(to_docx(module.render(complete, today=TODAY), module.PAGE_STYLE)))
    assert doc.core_properties.author == ""
    name = module.file_name(complete)
    assert name.endswith(".docx") and "Behera" not in name and "Mohanty" not in name
    assert module.TITLE and module.WHEN
    assert set(module.DEFAULTS) | set(module.PROPOSED) <= set(module.SPECS)


@pytest.mark.parametrize("template", TEMPLATES)
def test_an_empty_draft_of_every_format_shows_its_gaps_and_is_blocked(template: str) -> None:
    module: Any = TEMPLATES[template]
    assert "[Petitioner]" in module.render(Facts(), today=TODAY).plain_text()
    assert blocking(module.check(Facts(), today=TODAY))


def test_shared_fields_mean_the_same_in_every_format() -> None:
    """Changing the format keeps the facts, so one name must never hold two kinds of value."""
    seen: dict[str, tuple[str, tuple[str, ...]]] = {}
    for module in TEMPLATES.values():
        for spec in module.FIELDS:
            assert seen.setdefault(spec.name, (spec.kind, spec.options)) == (
                spec.kind,
                spec.options,
            )
            if spec.only_if:
                assert set(spec.only_if[1]) <= set(module.SPECS[spec.only_if[0]].options)
    assert all(name.startswith("deponent_") for name in PROFILE_SPECS)


def test_the_prompts_know_the_same_facts_and_formats_as_the_code() -> None:
    assert set(typing.get_args(ExtractField)) == set(EXTRACT_SPECS)
    assert set(TEMPLATES) == set(typing.get_args(PickedFormat)[:4])


# --- the order goes against the Rules --------------------------------------------------------

RULES = "show_cause_wa_pending_rules"


def test_the_rules_affidavit_follows_the_department_s_format() -> None:
    text = text_of(RULES, annexure_label="A/2", opposite_party_number="2")
    for expected in (
        "IN THE HON\u2019BLE HIGH COURT OF ORISSA: CUTTACK",
        "Show Cause Affidavit filed by the O.P. No.2",
        "it could be found that implementation of the said orders goes against the service "
        "condition and service benefits reflected in the Orissa Education (Leave of Teachers",
        "Rules, 1981 and the Orissa Aided Educational Institutions General Provident Funds Rules, "
        "1983.",
        "in view of the above position of law it was decided to file appeal",
        "annexed and marked as Annexure-A/2 for kind perusal.",
        "has become duty bound to await the result of the writ appeal",
        "allowing time till disposal of the writ appeal to file necessary compliance report",
        "Paragraphs 03 to 06 are true to my information",
        "Paragraphs 07 to 09 are my submissions",
        "NOTARY PUBLIC, CUTTACK",
    ):
        assert expected in text, expected
    assert text.index("I N D E X") < text.index("SHOW CAUSE AFFIDAVIT ON BEHALF")  # index first


def test_the_usual_rules_must_be_confirmed_by_the_officer() -> None:
    proposed = facts(RULES).with_fields({"rules_relied_on": FieldState(THREE_LAWS, "check")})
    issues = [i for i in show_cause_rules.check(proposed, today=TODAY) if i.severity == "blocking"]
    assert [(i.code, i.fields) for i in issues] == [("unconfirmed", ("rules_relied_on",))]
    assert "page" not in issues[0].message  # it did not come from the order
    one = text_of(RULES, rules_relied_on="Example Service Rules, 1990.")
    assert "reflected in the Example Service Rules, 1990." in one


# --- the order was set aside -----------------------------------------------------------------

ASIDE = "show_cause_order_set_aside"


def test_the_set_aside_affidavit_asks_for_the_contempt_case_to_be_dropped() -> None:
    text = text_of(ASIDE)
    for expected in (
        "The W.A. No. 2001/2024 was disposed of on 08.08.2024 by the Hon\u2019ble High Court with a "
        "direction as follows:",
        "\u201c6. This Court while setting aside the impugned order",
        "has set aside the order of the learned Single Bench dated 21.05.2024",
        "the State Opposite Parties were also directed to file their counter affidavit.",
        "ordered to maintain status quo until the disposal of the writ petition.",
        "The writ petition is still pending for adjudication",
        "no cause of action arises as on date",
        "kind order may please be passed for dropping of the contempt petition",
        "The extract of the relevant portion of the order dtd.08.08.2024 passed in the W.A. No. "
        "2001 of 2024",
    ):
        assert expected in text, expected
    assert codes(ASIDE, "warning") == set()


def test_only_what_the_appeal_order_did_is_sworn() -> None:
    text = text_of(ASIDE, wa_counter_directed="no", wa_expeditious="no", wa_status_quo="no")
    assert "counter affidavit" not in text and "expeditiously" not in text
    assert "ordered to maintain status quo" not in text
    # ... and an answer that contradicts the quoted order is pointed out.
    assert "status_quo_differs" in codes(ASIDE, "warning", wa_status_quo="no")
    assert "set_aside_not_quoted" in codes(
        ASIDE, "warning", wa_order_text="The appeal is dismissed.", wa_status_quo="no"
    )


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"wp_still_pending": "no"}, "petition_not_pending"),
        ({"wp_still_pending": None}, "missing"),
        ({"wa_order_date": "01.05.2024"}, "appeal_decided_before_order"),
        ({"wa_order_date": "01.01.2025"}, "appeal_order_in_future"),
        ({"wa_order_date": "08.08.2023"}, "appeal_decided_before_filed"),
    ],
)
def test_a_set_aside_affidavit_that_cannot_be_true_is_blocked(
    change: dict[str, str | None], code: str
) -> None:
    assert code in codes(ASIDE, **change)


# --- the speaking order ----------------------------------------------------------------------

ORDER = "speaking_order"


def test_the_speaking_order_follows_the_department_s_format() -> None:
    text = text_of(
        ORDER,
        approval_order="Orissa (Non-Government Colleges) Grant-in-aid Order, 2008",
        reasons="First reason.\nSecond reason.",
    )
    for expected in (
        "GOVERNMENT OF ODISHA\nDEPARTMENT OF HIGHER EDUCATION\nORDER\nHE-GIA 1-CASE-0000-2024 /HE.,",
        "(1) The petitioner, Ramesh Kumar Behera, Head Clerk, from Example College, Exampur, At/PO "
        "- Exampur, District - Jajpur, has filed writ petition W.P.(C) No. 12345/2024. He seeks a "
        "direction to sanction pension to the petitioner.",
        "(2) The Hon\u2019ble High Court disposed of the writ petition by Order dated 21.05.2024",
        "(3) The petitioner\u2019s post was approved in accordance with the Orissa",
        "(4) First reason.\n(5) Second reason.\n(6) That, the order of the Hon\u2019ble High Court "
        "dated 12.01.2024, passed in W.P.(C) No. 11111/2023 and related cases",
        "under W.A. No. 2002/2024, which is currently pending adjudication.",
        "Copy forwarded to the Principal, Example College",
        "/ Ramesh Kumar Behera, Retired Head Clerk, Son of Bijay Behera",
        "with reference to W.P.(C) No. 12345/2024.",
    ):
        assert expected in text, expected
    assert "decision_deferred" in codes(ORDER, "warning")


def test_the_app_never_decides_the_claim() -> None:
    assert "decision" not in speaking_order.DEFAULTS and "decision" not in speaking_order.PROPOSED
    assert codes(ORDER, decision=None) == {"missing"}
    assert "[Your decision]" in text_of(ORDER, decision=None)
    # Allowing or rejecting needs the officer's own words, and drops the wording about waiting.
    assert codes(ORDER, decision=speaking_order.REJECTED) == {"missing"}
    text = text_of(ORDER, decision=speaking_order.ALLOWED, decision_text="Pension is sanctioned.")
    assert "Pension is sanctioned." in text
    assert "hardly any scope" not in text and "pending adjudication" not in text


def test_a_related_appeal_filed_before_its_order_is_blocked() -> None:
    assert "appeal_before_order" in codes(ORDER, related_wa_year="2023")
    assert "related_order_in_future" in codes(ORDER, related_order_date="12.12.2024")


# --- facts written in the request ------------------------------------------------------------


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("our W.A. No. 2001/2024 is pending", {"wa_number": "2001", "wa_year": "2024"}),
        ("WA 2001 of 2024 pending, CONTC No. 7001 of 2024", {"wa_number": "2001"}),
        ("writ appeal no 2001/2024", {"wa_year": "2024", "related_wa_number": "2001"}),
    ],
)
def test_case_numbers_in_the_request_are_used(request_text: str, expected: dict[str, str]) -> None:
    got = facts_in_request(request_text)
    assert expected.items() <= {k: s.value for k, s in got.items()}.items()
    assert {s.status for s in got.values()} == {"entered"}


def test_two_different_appeals_in_the_request_are_not_guessed_between() -> None:
    assert facts_in_request("W.A. No. 1/2024 or W.A. No. 2/2024") == {}
    assert facts_in_request("make a letter") == {}


def test_the_set_aside_format_names_the_opposite_party_as_the_sample_does() -> None:
    assert show_cause_set_aside.DEFAULTS["contemnor_label"] == "Opp. Party"
