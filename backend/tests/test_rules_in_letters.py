"""Rules of the built-in rule book inside court documents and letters written from a court order.
All names, case numbers and laws are invented."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.core.errors import ProviderBusy
from app.drafting import show_cause_rules, speaking_order
from app.drafting.changes import apply_changes, show
from app.drafting.edits import Change
from app.drafting.evidence import PageText
from app.drafting.fields import Facts, FieldState
from app.drafting.rules import (
    Passage,
    Rule,
    RuleProposal,
    accept_rules,
    for_another_kind,
    settle,
)
from app.drafting.templates import TEMPLATES
from app.llm.base import LLMMessage
from app.prompt import (
    DRAFT_EXTRACT_SYSTEM_PROMPT,
    LETTER_RULEBOOK_RULE,
    LETTER_SYSTEM_PROMPT,
    RULE_PICK_SYSTEM_PROMPT,
    DraftExtraction,
    LetterModelOutput,
    LetterSegmentOutput,
    PickedRule,
    RulePick,
)
from app.rag.fake_embedder import FakeEmbedder
from app.rag.library import LibraryBook, read_library, write_book
from app.rag.ports import Chunk, ExtractedPage
from app.services.rulebook import claim_in
from tests.conftest import DIM
from tests.helpers import API, build_app, chat, fake_llm, letter_calls, ready_document, system_of
from tests.pdf_fixtures import LEAVE_POLICY
from tests.test_drafts_api import DIRECTIONS, FACTS, ORDER, fields

PENSION = "Example Retirement Benefit Rules, 1981"
LEAVE = "Example Leave Rules, 1977"
LAWS = [
    (PENSION, "5. (1) Full pensi0n shall be sanctioned to an employee after thirty years service."),
    (LEAVE, "14. Maternity leave shall not exceed ninety days from its commencement."),
]
FULL_PENSION = PickedRule(
    source="S1",
    applies_to="employees of the institutions of the rules",
    provision="Rule 5(1)",
    states="full pension is sanctioned to an employee after thirty years of service",
    quote="Full pension shall be sanctioned to an employee after thirty years service",
    fits="yes",
    question="",
)
SENTENCE = f"Rule 5(1) of the {PENSION} provides that {FULL_PENSION.states}."


def manual(root: Path, laws: Sequence[tuple[str, str]] = LAWS) -> LibraryBook:
    chunks = [
        Chunk(i, i + 1, i + 1, law, words, f"{law} > p{i + 1}\n{words}")
        for i, (law, words) in enumerate(laws)
    ]
    return write_book(
        root,
        slug="manual",
        filename="The Example Manual",
        pages=[ExtractedPage(i + 1, words) for i, (_, words) in enumerate(laws)],
        chunks=chunks,
        vectors=FakeEmbedder(dimension=DIM).embed_documents([c.indexed_text for c in chunks]),
        embedding_model="fake-embedder",
        topics=[],
    )


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


class Model:
    """Answers extraction and rule picking; tests change which rules it picks."""

    def __init__(self) -> None:
        self.rules: list[PickedRule] = [FULL_PENSION]
        self.busy = False
        self.sources = ""

    def __call__(self, messages: Sequence[LLMMessage]) -> BaseModel:
        if system_of(messages) == DRAFT_EXTRACT_SYSTEM_PROMPT:
            return DraftExtraction(
                document_kind="writ_petition_order", facts=FACTS, directions=DIRECTIONS
            )
        assert system_of(messages) == RULE_PICK_SYSTEM_PROMPT
        if self.busy:
            raise ProviderBusy()
        self.sources = messages[-1].content
        # Point at the pension passage whichever number the search gave it.
        number = self.sources[: self.sources.index("5. (1)")].count("<source id=")
        rules = [r.model_copy(update={"source": f"S{number}"}) for r in self.rules]
        return RulePick(working="", rules=rules)


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def app(engine: Engine, tmp_path: Path, model: Model) -> FastAPI:
    app = build_app(tmp_path, llm=fake_llm(qa=model), books=[manual(tmp_path / "books")])
    app.state.container.library.load()
    return app


def new_draft(app: FastAPI, tmp_path: Path, template: str) -> tuple[TestClient, dict[str, Any]]:
    client = TestClient(app)
    order = ready_document(app, tmp_path, ORDER)
    response = client.post(f"{API}/drafts", json={"document_id": order, "template": template})
    assert response.status_code == 201, response.text
    return client, response.json()


def test_the_affidavit_names_the_law_found_in_the_manual(
    app: FastAPI, tmp_path: Path, engine: Engine
) -> None:
    client, draft = new_draft(app, tmp_path, "show_cause_wa_pending_rules")
    field = fields(draft)["rules_relied_on"]
    assert (field["value"], field["status"]) == (PENSION, "check")
    assert any("rules_relied_on" in i["fields"] for i in draft["issues"])  # must be confirmed
    [rule] = draft["rules"]
    assert (rule["law"], rule["provision"], rule["page"]) == (PENSION, "Rule 5(1)", 1)
    assert rule["book"] == "The Example Manual" and rule["excerpt"] == LAWS[0][1]
    with engine.connect() as conn:
        kinds = set(conn.execute(text("SELECT kind FROM generations")).scalars())
    assert kinds == {"draft_extract", "book_search", "rule_pick"}

    # The same rules go into another format, without asking the model again.
    changed = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": draft["revision"], "template": "speaking_order"},
    ).json()
    reasons = fields(changed)["reasons"]
    assert reasons["value"].splitlines()[1:] == [SENTENCE] and reasons["status"] == "check"
    assert changed["rules"] == draft["rules"]


def test_what_the_officer_wrote_stays_when_the_order_is_read_again(
    app: FastAPI, tmp_path: Path, model: Model
) -> None:
    client, draft = new_draft(app, tmp_path, "speaking_order")
    saved = client.patch(
        f"{API}/drafts/{draft['id']}",
        json={"revision": draft["revision"], "fields": {"reasons": "My own reason."}},
    ).json()
    again = client.post(
        f"{API}/drafts/{draft['id']}/reread", json={"revision": saved["revision"]}
    ).json()
    assert fields(again)["reasons"]["value"] == "My own reason."
    assert len(again["rules"]) == 1


@pytest.mark.parametrize("problem", ["busy", "none", "made_up"])
def test_without_a_rule_in_the_manual_the_draft_names_none(
    app: FastAPI, tmp_path: Path, model: Model, problem: str
) -> None:
    model.busy = problem == "busy"
    made_up = "Every employee is entitled to double pension on demand at any time"
    model.rules = (
        [FULL_PENSION.model_copy(update={"quote": made_up})] if problem == "made_up" else []
    )
    _, draft = new_draft(app, tmp_path, "show_cause_wa_pending_rules")
    assert draft["rules"] == []
    assert fields(draft)["rules_relied_on"]["value"] is None
    assert any(i["code"] == "missing" and "rules_relied_on" in i["fields"] for i in draft["issues"])
    assert draft["can_export"] is False


def test_the_standard_wording_needs_its_laws_in_the_manual(
    engine: Engine, tmp_path: Path, model: Model
) -> None:
    """The department's usual laws and reasons are offered in a pension claim, each with its page
    in the manual; the statement no rule book can prove is pointed out."""
    model.rules = []
    laws = [*speaking_order.USUAL_LAWS, *show_cause_rules.USUAL_LAWS[:1]]
    book = manual(tmp_path / "books", [*LAWS, *((law, f"1. Title of {law}.") for law in laws)])
    app = build_app(tmp_path, llm=fake_llm(qa=model), books=[book])
    app.state.container.library.load()
    client, draft = new_draft(app, tmp_path, "speaking_order")
    assert "Rule 3 of the Odisha Aided" in fields(draft)["reasons"]["value"]
    assert fields(draft)["reasons"]["status"] == "check"
    assert [(r["law"], r["page"]) for r in draft["rules"]] == [(laws[0], 3), (laws[1], 4)]
    assert "not_in_rules" in {i["code"] for i in draft["issues"]}

    changed = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": draft["revision"], "template": "show_cause_wa_pending_rules"},
    ).json()
    cited = fields(changed)["rules_relied_on"]["value"].splitlines()
    assert len(cited) == 2  # the third law is not in this manual
    assert cited[0].startswith("Orissa Education (Leave of Teachers")


def test_the_real_manual_holds_every_law_of_the_standard_wording() -> None:
    [book] = read_library()
    for module in TEMPLATES.values():
        assert set(module.USUAL_LAWS) <= set(book.sections())


PASSAGE = Passage("S1", "Book", PENSION, 7, "5. (1) Full pensi0n is due after 30 years of serv~ce.")
QUOTE = "Full pension is due after 30 years of service"


@pytest.mark.parametrize(
    ("proposal", "kept"),
    [
        (RuleProposal("S1", "Rule 5(1)", "pension is due after 30 years", QUOTE), "Rule 5(1)"),
        (RuleProposal("S1", "Rule 9", "pension is due after 30 years", QUOTE), ""),
        (RuleProposal("S1", "Rule 5(1)", "pension is due after 20 years", QUOTE), None),
        (RuleProposal("S9", "Rule 5(1)", "pension is due after 30 years", QUOTE), None),
        (RuleProposal("S1", "Rule 5(1)", "pension is due after 30 years", "Full pension"), None),
        (RuleProposal("S1", "Rule 5(1)", "", QUOTE), None),
    ],
)
def test_only_a_rule_that_is_really_in_the_passage_is_kept(
    proposal: RuleProposal, kept: str | None
) -> None:
    assert [r.provision for r in accept_rules([proposal], [PASSAGE])] == (
        [] if kept is None else [kept]
    )


@pytest.mark.parametrize(
    ("quote", "kept"),
    [
        ("The bonus found admissible shall be sanctioned by the Director of the region", True),
        ("The bonus found admissible may be refused by the Principal of the college", False),
        ("The arrears shall be released by the Director within three months of the claim", False),
    ],
)
def test_a_badly_scanned_line_is_still_recognised_but_nothing_else(quote: str, kept: bool) -> None:
    scan = (
        "9. An 0rder is given in writing. 1[10. Th~ bom;us foundadmisSible Sh~1I be sanctl~med "
        "by t~~ Dlrect,?r 0f th~ reglon. On receipt of orderaf sarictioh the bill is drawn."
    )
    proposal = RuleProposal("S1", "Rule 10", "the bonus is sanctioned by the Director", quote)
    assert bool(accept_rules([proposal], [replace(PASSAGE, text=scan)])) is kept


@pytest.mark.parametrize(
    ("law", "case", "left_out"),
    [
        ("Pension of Taken Over High Schools", "a Lecturer of an aided college", True),
        ("Private Colleges Rules, 1991", "Headmaster of a High School", True),
        ("Private Colleges Rules, 1991", "a Lecturer of an aided college", False),
        ("Employees Retirement Benefit Rules, 1981", "a Lecturer of an aided college", False),
        ("Colleges and Higher Secondary Schools Order, 2008", "a Lecturer of a college", False),
        ("High Schools Order, 2004", "a teacher in a school, later at a college", False),
        ("High Schools Order, 2004", "the petitioner asks for his pension", False),
    ],
)
def test_a_law_for_another_kind_of_institution_is_not_offered(
    law: str, case: str, left_out: bool
) -> None:
    assert for_another_kind(law, case) is left_out


def test_a_rule_is_written_the_same_way_however_the_model_words_it() -> None:
    states = "the rule provides that pension is due after 30 years"
    [rule] = accept_rules([RuleProposal("S1", "5.(1)", states, QUOTE)], [PASSAGE])
    assert (rule.provision, rule.states) == ("Rule 5(1)", "pension is due after 30 years")


def test_one_answer_settles_every_rule_that_raised_the_same_question() -> None:
    def doubt(page: int, question: str) -> Rule:
        return Rule("Book", PENSION, f"Rule {page}", "x", page, "", "doubt", question)

    rules = [doubt(1, "Is he a teacher?"), doubt(2, "Is he a teacher?"), doubt(3, "Is it aided?")]
    left = settle(rules, {rules[0].key: False})
    assert [r.page for r in left] == [3] and left[0].origin == "doubt"
    used = settle(rules, {rules[0].key: True})
    assert [r.origin for r in used] == ["claim", "claim", "doubt"]


def test_a_rule_with_a_figure_the_scan_does_not_show_is_named_not_written() -> None:
    facts = Facts()
    document = TEMPLATES["show_cause_wa_pending"].render(facts, today=date(2026, 1, 1))
    shown = show(document, facts, TEMPLATES["show_cause_wa_pending"])

    def add(text: str) -> tuple[Facts, list[str], list[str]]:
        return apply_changes(
            facts,
            shown,
            [Change("add", "P2", text, source="S1")],
            message="add the pension rule",
            document=document,
            order="",
            passages=[PASSAGE],
        )

    same, done, unclear = add("Rule 5(1) gives full pension after 33 years.")
    assert (same, done, unclear) == (facts, [], [f"{PENSION}, page 7"])
    changed, done, unclear = add("Rule 5(1) gives full pension after 30 years.")
    assert done and not unclear
    assert [(r.law, r.page, r.origin) for r in changed.rules] == [(PENSION, 7, "edit")]


def test_the_rules_in_a_draft_are_numbered_as_the_officer_counts_them() -> None:
    module = TEMPLATES["speaking_order"]
    rules = [
        Rule("Book", PENSION, "Rule 5(1)", "full pension needs thirty years", 1, "", "claim"),
        Rule("Book", PENSION, "Rule 6", "all approved service counts", 2, "", "claim"),
    ]
    lines = "\n".join(["The matter has been reviewed.", *(r.sentence() for r in rules)])
    facts = Facts(rules=rules).with_fields({"reasons": FieldState(lines, "check")})
    document = module.render(facts, today=date(2026, 1, 1))
    marked = [p for p in show(document, facts, module).paragraphs if "states rule" in p]
    assert [("states rule 1" in p, "thirty years" in p) for p in marked] == [
        (True, True),
        (False, False),
    ]
    assert "states rule 2" in marked[1] and "approved service" in marked[1]


@pytest.mark.parametrize(
    ("law", "begins"),
    [
        (
            "Example Order, 1994 [Repealed]",
            "The Example Order, 1994 (since repealed) provides that",
        ),
        ("Example Leave Rules, 1977", "The Example Leave Rules, 1977 provide that"),
        ("Orders under the Example Act", "The Orders under the Example Act provide that"),
        ("Pension under the Example Rules", "The Pension under the Example Rules provides that"),
    ],
)
def test_a_law_without_a_rule_number_is_still_a_whole_sentence(law: str, begins: str) -> None:
    rule = Rule("Book", law, "", "grants stop in 2004", 3, "")
    assert rule.sentence() == f"{begins} grants stop in 2004."


def test_the_search_uses_the_words_that_say_what_is_claimed() -> None:
    pages = [
        PageText(
            1, "IN THE HIGH COURT. Heard counsel. The petitioner prays for sanction of pension."
        ),
        PageText(2, "The matter is adjourned."),
    ]
    assert claim_in(pages) == "The petitioner prays for sanction of pension."


def letter(cited: str) -> LetterModelOutput:
    return LetterModelOutput(
        working="",
        status="ready",
        questions=[],
        issues=[],
        segments=[
            LetterSegmentOutput(tag="FORMAL", text="Sir,\n", citations=[]),
            LetterSegmentOutput(tag="DOC", text="The rule on pension applies.", citations=[cited]),
        ],
    )


def test_a_letter_about_a_court_order_can_cite_the_manual(engine: Engine, tmp_path: Path) -> None:
    def write(messages: Sequence[LLMMessage]) -> BaseModel:
        content = messages[-1].content
        at = content.index(f'rulebook="The Example Manual" section="{PENSION}"')
        return letter(content[:at].rsplit('<source id="', 1)[1].split('"')[0])

    llm = fake_llm(letter=write, intent="letter", qa=lambda _: _letter_wanted())
    app = build_app(tmp_path, llm=llm, books=[manual(tmp_path / "books")])
    app.state.container.library.load()
    order = ready_document(app, tmp_path, ORDER)
    reply = chat(TestClient(app), order, "Write a letter to the Director forwarding this").json()
    assert reply["kind"] == "letter_ready", reply
    [citation] = reply["citations"]
    assert (citation["book"], citation["section"]) == ("The Example Manual", PENSION)
    [call] = letter_calls(llm)
    assert system_of(call) == LETTER_SYSTEM_PROMPT + LETTER_RULEBOOK_RULE


def _letter_wanted() -> BaseModel:
    from app.prompt import FormatPick

    return FormatPick(format="ordinary_letter", evidence="Write a letter to the Director")


def test_a_letter_from_any_other_pdf_does_not_use_the_manual(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(letter=lambda _: letter("S1"), intent="letter")
    app = build_app(tmp_path, llm=llm, books=[manual(tmp_path / "books")])
    app.state.container.library.load()
    policy = ready_document(app, tmp_path, LEAVE_POLICY)
    chat(TestClient(app), policy, "Write a leave letter")
    [call] = letter_calls(llm)
    assert system_of(call) == LETTER_SYSTEM_PROMPT
    assert "rulebook=" not in call[-1].content
