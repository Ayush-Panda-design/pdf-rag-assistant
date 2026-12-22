"""Drafting from a court order: evidence checks, the template's checks, its wording and the
Word file. No database and no model: app.drafting is pure."""

import io
import typing
from datetime import date

import pytest
from docx import Document as open_docx

from app.drafting import show_cause as sc
from app.drafting.evidence import PageText, dates_in, find_quote, normalise, parse_date
from app.drafting.fields import Direction, Facts, FieldState, InvalidValue, clean_value
from app.drafting.intake import Proposal, accept_directions, accept_facts
from app.drafting.word import to_docx
from app.prompt import ExtractField

TODAY = date(2024, 9, 2)

# Invented parties: no real names in the tests.
COMPLETE = {
    "contc_number": "7001",
    "contc_year": "2024",
    "wp_number": "12345",
    "wp_year": "2024",
    "order_date": "21.05.2024",
    "petitioner_name": "Ramesh Kumar Behera",
    "relief_sought": "for issue of direction to sanction pension to the petitioner",
    "retirement_date": "31.03.2024",
    "wa_number": "2001",
    "wa_year": "2024",
    "interim_order": "no",
    "opposite_party_number": "1",
    "deponent_name": "Asha Mohanty",
    "deponent_age": "44",
    "deponent_parent": "Bijay Mohanty",
    "deponent_relation": "D/o",
    "deponent_pronoun": "she",
    "deponent_designation": "Commissioner-cum-Secretary",
    "deponent_joined_on": "12.06.2023",
}
DIRECTIONS = (
    Direction(
        "5. The Opp. Party No.1 shall take a lawful decision within three months.", 2, "found"
    ),
    Direction(
        "6. With the aforesaid observation and direction, the Writ Petition stands disposed of.",
        2,
        "found",
    ),
)


def facts(**overrides: str | None) -> Facts:
    values = {**sc.DEFAULTS, **COMPLETE, **overrides}
    built = Facts(
        fields={k: FieldState(v, "entered") for k, v in values.items() if v is not None},
        directions=DIRECTIONS,
    )
    return built.with_fields(sc.derived_defaults(built))


def codes(f: Facts, severity: str = "blocking") -> set[str]:
    return {i.code for i in sc.check(f, today=TODAY) if i.severity == severity}


# --- evidence --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "dated 22.11.2023",
        "dtd.22/11/2023",
        "on 22-11-23",
        "the 22nd November, 2023",
        "22nd day of November 2023",
        "November 22, 2023",
        "22 Nov. 2023",
    ],
)
def test_dates_are_read_in_the_ways_orders_write_them(text: str) -> None:
    assert date(2023, 11, 22) in dates_in(text)


def test_an_impossible_date_is_not_a_date() -> None:
    assert dates_in("31.02.2024") == []
    assert parse_date("31.02.2024") is None


def test_comparison_ignores_line_breaks_quotes_and_broken_words() -> None:
    assert normalise("the Hon\u2019ble   Court\nhas dis- posed") == "the hon'ble court has disposed"


def test_a_quote_is_found_on_its_page_or_another() -> None:
    pages = [PageText(1, "Nothing here."), PageText(2, "W.P.(C) No. 12345 of 2024 is disposed.")]
    assert find_quote("W.P.(C) No. 12345 of 2024", pages, hint=1) == 2
    assert find_quote("W.P.(C) No. 99999 of 2024", pages, hint=2) is None
    assert find_quote("No.", pages, hint=2) is None  # too short to prove anything


# --- what the model proposed -----------------------------------------------------------------

PAGES = [
    PageText(
        1,
        "W.P.(C) No. 12345 of 2023\nRamesh Kumar Behera ... Petitioner\nThe petitioner "
        "seeks a direction to sanction pension. He retired on 31.01.2022.",
    ),
    PageText(2, "Order dated 22nd November, 2023\n6. The Writ Petition stands disposed of."),
]


def accept(*proposals: Proposal) -> dict[str, FieldState]:
    return accept_facts(sc.SPECS, list(proposals), PAGES)


def test_a_value_in_its_quote_on_the_page_is_found() -> None:
    got = accept(
        Proposal("wp_number", "12345", 1, "W.P.(C) No. 12345 of 2023"),
        Proposal("order_date", "22.11.2023", 2, "Order dated 22nd November, 2023"),
        Proposal("petitioner_name", "Ramesh Kumar Behera", 1, "Ramesh Kumar Behera ... Petitioner"),
    )
    assert {n: s.status for n, s in got.items()} == {
        "wp_number": "found",
        "order_date": "found",
        "petitioner_name": "found",
    }
    assert got["order_date"].page == 2


def test_an_invented_value_or_quote_must_be_checked() -> None:
    got = accept(
        Proposal("wp_number", "54321", 1, "W.P.(C) No. 12345 of 2023"),  # not in its quote
        Proposal("wp_year", "2023", 1, "W.P.(C) No. 12345 of 2023 (Cuttack)"),  # quote not there
        Proposal("order_date", "10.06.2020", 2, "Order dated 22nd November, 2023"),
    )
    assert {s.status for s in got.values()} == {"check"}


def test_a_paraphrase_is_always_checked_even_with_a_real_quote() -> None:
    got = accept(
        Proposal(
            "relief_sought",
            "for issue of direction to sanction pension",
            1,
            "seeks a direction to sanction pension",
        )
    )
    assert got["relief_sought"].status == "check"
    assert got["relief_sought"].page == 1


def test_a_date_written_in_words_is_stored_as_dd_mm_yyyy() -> None:
    got = accept(
        Proposal("order_date", "22nd November, 2023", 2, "Order dated 22nd November, 2023")
    )
    assert got["order_date"].value == "22.11.2023" and got["order_date"].status == "found"


def test_unusable_or_unasked_values_are_dropped() -> None:
    got = accept(
        Proposal("wp_number", "not stated", 1, "W.P.(C) No. 12345 of 2023"),
        Proposal("wa_number", "2001", 1, "W.P.(C) No. 12345 of 2023"),
    )
    assert got == {}


def test_a_found_value_wins_over_a_doubtful_one_for_the_same_field() -> None:
    got = accept(
        Proposal("wp_year", "2023", 1, "nowhere in the order"),
        Proposal("wp_year", "2023", 1, "W.P.(C) No. 12345 of 2023"),
    )
    assert got["wp_year"].status == "found"


def test_quoted_directions_are_checked_word_for_word() -> None:
    got = accept_directions(
        [(2, "6. The Writ Petition stands\ndisposed of."), (2, "7. Costs of Rs. 5,000.")], PAGES
    )
    assert [(d.status, d.page) for d in got] == [("found", 2), ("check", 2)]
    assert got[0].text == "6. The Writ Petition stands disposed of."


def test_the_prompt_asks_for_exactly_the_template_s_extracted_fields() -> None:
    assert set(typing.get_args(ExtractField)) == {s.name for s in sc.FIELDS if s.extract}


# --- officer input ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "raw", "expected"),
    [
        ("order_date", "1.6.2024", "01.06.2024"),
        ("wp_number", " 12345 ", "12345"),
        ("petitioner_name", "  Ramesh   Kumar ", "Ramesh Kumar"),
        ("retirement_date", "", None),
    ],
)
def test_officer_values_are_normalised(name: str, raw: str, expected: str | None) -> None:
    assert clean_value(sc.SPECS[name], raw) == expected


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("order_date", "2024-06-01"),
        ("order_date", "31.02.2024"),
        ("wp_number", "12A"),
        ("wp_year", "24"),
        ("interim_order", "maybe"),
        ("petitioner_name", "x" * 301),
    ],
)
def test_bad_officer_values_are_refused(name: str, raw: str) -> None:
    with pytest.raises(InvalidValue):
        clean_value(sc.SPECS[name], raw)


# --- the template's checks -------------------------------------------------------------------


def test_a_complete_draft_has_nothing_blocking() -> None:
    assert codes(facts()) == set()
    assert "no_stay" in codes(facts(), "warning")


def test_an_order_dated_before_its_petition_is_blocked() -> None:
    """One of the department's own drafts dated a 2023 petition's order 10.06.2020."""
    assert "order_before_petition" in codes(facts(wp_year="2023", order_date="10.06.2020"))


def test_an_appeal_decided_before_the_order_is_blocked() -> None:
    """Another dismissed an appeal eight years before the order it appealed."""
    bad = facts(
        interim_order="yes",
        interim_order_date="19.01.2016",
        interim_order_text="Status quo shall be maintained.",
    )
    assert {"interim_before_order", "interim_before_appeal"} <= codes(bad)
    assert "appeal_before_order" in codes(facts(wa_year="2023"))
    assert "contempt_before_order" in codes(facts(contc_year="2023"))


def test_dates_in_the_future_are_blocked() -> None:
    assert {"order_in_future", "year_in_future"} <= codes(
        facts(order_date="01.01.2025", contc_year="2025")
    )
    assert "joined_in_future" in codes(facts(deponent_joined_on="01.10.2024"))
    assert "retired_in_future" in codes(facts(retirement_date="01.10.2024"))


def test_missing_and_unconfirmed_facts_block_export() -> None:
    f = facts(wa_number=None).with_fields(
        {"wp_number": FieldState("12345", "check", page=1, quote="W.P.(C) No. 12345")}
    )
    issues = sc.check(f, today=TODAY)
    assert {(i.code, i.fields) for i in issues if i.severity == "blocking"} == {
        ("missing", ("wa_number",)),
        ("unconfirmed", ("wp_number",)),
    }
    assert "page 1" in next(i.message for i in issues if i.code == "unconfirmed")
    assert "missing_directions" in codes(Facts(fields=f.fields))
    doubtful = Facts(fields=facts().fields, directions=[Direction("6. Disposed.", 2, "check")])
    assert "unconfirmed_directions" in codes(doubtful)


def test_a_stay_needs_its_date_and_words() -> None:
    assert codes(facts(interim_order="yes")) >= {"missing"}
    assert "no_stay" not in codes(
        facts(
            interim_order="yes", interim_order_date="01.08.2024", interim_order_text="Status quo."
        ),
        "warning",
    )


def test_an_old_saved_age_is_flagged() -> None:
    f = facts().with_fields({"deponent_age": FieldState("44", "profile")})
    issues = sc.check(f, today=TODAY, profile_age_recorded=date(2023, 6, 1))
    assert "age_may_be_old" in {i.code for i in issues}


# --- the wording -----------------------------------------------------------------------------


def text_of(f: Facts) -> str:
    return sc.render(f, today=TODAY).plain_text()


def test_the_affidavit_follows_the_department_s_format() -> None:
    text = text_of(facts())
    for expected in (
        "IN THE HON\u2019BLE HIGH COURT OF ORISSA, CUTTACK",
        "CONTC No. 7001 of 2024",
        "(Arising out of order dtd.21.05.2024 passed in W.P.(C) No. 12345 of 2024)",
        "SHOW CAUSE AFFIDAVIT ON BEHALF OF OPPOSITE PARTY No.1",
        "I, Asha Mohanty, aged about 44 years, D/o- Bijay Mohanty, at present working as "
        "Commissioner-cum-Secretary, Higher Education Department, Govt. of Odisha, Bhubaneswar,",
        "1. That, I have joined as Commissioner-cum-Secretary in the Higher Education "
        "Department on 12.06.2023. (F.N.).",
        "filed W.P.(C) No. 12345 of 2024 before the Hon\u2019ble Court for issue of direction to "
        "sanction pension to the petitioner as he has retired from service since 31.03.2024",
        "\u201c5. The Opp. Party No.1 shall take a lawful decision within three months.",
        "Writ Petition stands disposed of.\u201d",
        "W.A. No. 2001/2024 (State of Odisha and another Vrs. Ramesh Kumar Behera)",
        "annexed herewith as Annexure-A/1.",
        "She always takes sincere steps",
        "kind orders dtd.21.05.2024 passed in W.P.(C) No.12345/2024",
        "Solemnly affirmed before me by Asha Mohanty",
        "I N D E X",
        "Show Cause Affidavit by O.P. No.1",
    ):
        assert expected in text, expected
    assert "[" not in text  # no gaps in a complete draft


def test_the_verification_clause_counts_its_own_paragraphs() -> None:
    text = text_of(facts())
    assert (
        "8. That, the statements made above in Paragraphs 01 to 02 are true to the best of my "
        "knowledge and belief and those statements made in Paragraphs 03 to 05 are true to my "
        "information derived from the records & the statements made in Paragraphs 06 to 07 "
        "are my submissions"
    ) in text
    with_stay = text_of(
        facts(
            interim_order="yes",
            interim_order_date="01.08.2024",
            interim_order_text="Till then, status quo shall be maintained.",
        )
    )
    assert "6. That, the Hon\u2019ble Division Bench by order dated 01.08.2024" in with_stay
    assert "Paragraphs 03 to 06 are true to my information" in with_stay
    assert "Paragraphs 07 to 08 are my submissions" in with_stay
    assert "9. That, the statements made above" in with_stay


def test_gaps_show_in_the_preview() -> None:
    text = text_of(facts(wa_number=None, opposite_party_number=None))
    assert "W.A. No. [W.A. number]/2024" in text
    assert "ON BEHALF OF OPPOSITE PARTY." in text


def test_the_file_name_carries_the_case_number_but_no_names() -> None:
    assert sc.file_name(facts()) == "Show cause affidavit CONTC 7001 of 2024.docx"


# --- the Word file ---------------------------------------------------------------------------


def test_the_word_file_matches_the_department_s_layout() -> None:
    doc = open_docx(io.BytesIO(to_docx(sc.render(facts(), today=TODAY))))
    section = doc.sections[0]
    assert round(section.page_width.cm, 1) == 21.0 and round(section.page_height.cm, 1) == 29.7
    assert round(section.left_margin.cm, 1) == 5.0 == round(section.right_margin.cm, 1)
    normal = doc.styles["Normal"]
    assert normal.font.name == "Times New Roman" and normal.font.size.pt == 14
    assert normal.paragraph_format.line_spacing == 1.5
    body = "\n".join(p.text for p in doc.paragraphs)
    assert "SHOW CAUSE AFFIDAVIT ON BEHALF OF OPPOSITE PARTY No.1" in body
    assert "8.\tThat, the statements made above in Paragraphs 01 to 02" in body
    index = doc.tables[0]
    assert [c.text for c in index.rows[0].cells] == ["Sl. No.", "Items", "Pages"]
    assert "Copy of the status report of W.A. No. 2001/2024" in index.rows[2].cells[1].text
    assert doc.core_properties.author == ""
    quote = next(p for p in doc.paragraphs if p.text.startswith("\u201c5."))
    assert all(run.bold for run in quote.runs)
