"""A court order attached in the rule book's chat: the case is read from the order, the rules from
the book, and a rule that may not fit is asked about with its page. The cases are invented."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.prompt import (
    ATTACH_ORDER_HINT,
    DRAFT_TOLD_SYSTEM_PROMPT,
    INTENT_ORDER_RULE,
    INTENT_SYSTEM_PROMPT,
    ORDER_RULES_NONE,
    PREPARE_DOCUMENT_OPTION,
    REFUSAL_TEXT,
    RULE_PICK_SYSTEM_PROMPT,
    FormatPick,
)
from app.services.smalltalk import _OTHER_KINDS, _kind
from tests.helpers import API, build_app, chat, qa_output, ready_document
from tests.test_format_detection import ORDER, Model, draft_of, fields
from tests.test_rules_in_letters import LEAVE, PENSION, SENTENCE, manual

RULES = FormatPick(format="show_cause_wa_pending_rules", evidence="goes against the pension rules")
REQUEST = "W.A. 2001/2024 is pending as the order goes against the pension rules. Make the reply"
ASKED = "Was the college under the Direct Payment system?"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


class Case:
    """The app with a rule book, and a court order the officer has uploaded."""

    def __init__(self, tmp_path: Path) -> None:
        self.model = Model()
        self.model.pick = RULES
        shipped = manual(tmp_path / "books")
        self.app = build_app(tmp_path, llm=self.model.llm, books=[shipped])
        self.app.state.container.library.load()
        self.client = TestClient(self.app)
        self.manual = str(shipped.document_id)
        self.order = ready_document(self.app, tmp_path, ORDER)

    def say(self, message: str, **extra: object) -> dict:  # type: ignore[type-arg]
        response = chat(self.client, self.manual, message, **extra)
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]


@pytest.fixture
def case(engine: Engine, tmp_path: Path) -> Case:
    return Case(tmp_path)


def test_the_case_is_read_from_the_order_and_the_rules_from_the_book(case: Case) -> None:
    reply = case.say(REQUEST, order_id=case.order)
    draft = draft_of(case.client, reply)
    assert reply["draft"]["document_id"] == case.order == draft["document_id"]
    assert fields(draft)["wp_number"]["status"] == "found"
    assert fields(draft)["wp_number"]["page"] == 1
    assert PENSION in [r["law"] for r in draft["rules"]]

    history = case.client.get(f"{API}/chat/history?document_id={case.manual}").json()
    assert history["items"][0]["order"] == {"id": case.order, "filename": "policy.pdf"}


def test_the_order_stays_attached_for_questions_about_it(case: Case) -> None:
    talk = case.say(REQUEST, order_id=case.order)["conversation_id"]
    case.model.intent = "question"
    seen: list[str] = []

    def answer(messages):  # type: ignore[no-untyped-def]
        seen.append(messages[-1].content)
        return qa_output(answer="It directs a decision.", citations=["S1"])

    case.model.qa = answer
    reply = case.say("What does the order direct?", conversation_id=talk)
    assert reply["kind"] == "answer"
    assert "Petitioner" in seen[0] and PENSION not in seen[0]
    case.say("How is full pension worked out?", conversation_id=talk)
    assert PENSION in seen[1]


def test_what_the_officer_told_first_stays_when_the_order_comes_later(case: Case) -> None:
    first = case.say(REQUEST)
    assert draft_of(case.client, first)["pages_total"] is None
    second = case.say("here is the order", order_id=case.order, conversation_id=_talk(first))
    draft = draft_of(case.client, second)
    assert draft["template"] == "show_cause_wa_pending_rules"
    assert draft["pages_total"] and second["draft"]["id"] != first["draft"]["id"]
    assert fields(draft)["wa_number"]["value"] == "2001"


DETAILS = """Write the speaking order. We are rejecting the claim.
File number: HE-PEN-2-CASE-0451-2026.
College: Example College, At/P.O. Exampur, District Sampleganj.
Decision: The claim is rejected, as the service was not approved."""
GIVEN = [
    ("file_number", "HE-PEN-2-CASE-0451-2026"),
    ("institution", "Example College"),
    ("institution_address", "At/P.O. Exampur, District Sampleganj"),
    ("decision_text", "The claim is rejected, as the service was not approved."),
]


def _speaking(case: Case) -> None:
    case.model.pick = FormatPick(format="speaking_order", evidence="Write the speaking order")


def test_one_message_with_the_order_gives_what_the_order_does_not_hold(case: Case) -> None:
    _speaking(case)
    invented = ("petitioner_address", "Son of Somebody Else, Cuttack")
    case.model.told = [*GIVEN, invented, ("wp_number", "451")]
    reply = case.say(DETAILS, order_id=case.order)
    got = fields(draft_of(case.client, reply))
    assert {n: (got[n]["value"], got[n]["status"]) for n, _ in GIVEN} == {
        n: (v, "entered") for n, v in GIVEN
    }
    # Only what the message says, and never over what was read from the order.
    assert got["petitioner_address"]["value"] is None
    assert (got["wp_number"]["value"] != "451") and got["wp_number"]["status"] == "found"
    [call] = case.model.calls(DRAFT_TOLD_SYSTEM_PROMPT)
    assert "file_number" in call[-1].content and "wp_number" not in call[-1].content
    # The decision is the officer's to confirm.
    assert (got["decision"]["value"], got["decision"]["status"]) == ("Claim rejected", "check")


def test_the_draft_is_made_even_when_the_message_could_not_be_read(case: Case) -> None:
    _speaking(case)
    case.model.busy_on = DRAFT_TOLD_SYSTEM_PROMPT
    got = fields(draft_of(case.client, case.say(DETAILS, order_id=case.order)))
    assert got["file_number"]["value"] is None and got["wp_number"]["status"] == "found"


def test_a_short_request_is_not_read_for_details(case: Case) -> None:
    _speaking(case)
    draft_of(case.client, case.say("Write the speaking order", order_id=case.order))
    assert not case.model.calls(DRAFT_TOLD_SYSTEM_PROMPT)


def _talk(reply: dict) -> str:  # type: ignore[type-arg]
    return str(reply["conversation_id"])


def test_a_rule_that_may_not_fit_is_asked_about_with_its_page(case: Case) -> None:
    case.model.doubt = {"fits": "unsure", "question": ASKED}
    reply = case.say(REQUEST, order_id=case.order)
    assert ASKED in reply["rule_question"]
    [page] = reply["citations"]
    assert page["section"] == PENSION and page["book"] and page["page_start"]
    draft = draft_of(case.client, reply)
    [doubt] = [r for r in draft["rules"] if r["origin"] == "doubt"]
    assert "rule_in_doubt" in {i["code"] for i in draft["issues"]} and not draft["can_export"]
    assert reply["options"] == [f"Yes, use {doubt['key']}", f"No, leave out {doubt['key']}"]

    answered = case.say(reply["options"][0], conversation_id=_talk(reply))
    assert answered["rule_question"] is None
    draft = draft_of(case.client, answered)
    assert "doubt" not in {r["origin"] for r in draft["rules"]}
    assert "rule_in_doubt" not in {i["code"] for i in draft["issues"]}


def test_a_rule_the_officer_leaves_out_is_not_in_the_draft(case: Case) -> None:
    case.model.doubt = {"fits": "unsure", "question": ASKED}
    draft = draft_of(case.client, case.say(REQUEST, order_id=case.order))
    [doubt] = [r for r in draft["rules"] if r["origin"] == "doubt"]
    saved = case.client.patch(
        f"{API}/drafts/{draft['id']}",
        json={"revision": draft["revision"], "rule_answers": {doubt["key"]: False}},
    ).json()
    assert doubt["key"] not in [r["key"] for r in saved["rules"]]


HOW_MANY = "in this court order pdf, how many rules from the manual is related"


def test_the_rules_an_order_comes_under_are_listed_with_their_pages(case: Case) -> None:
    case.model.intent = "order_rules"
    reply = case.say(HOW_MANY, order_id=case.order)
    assert reply["kind"] == "answer"
    opening, listed = reply["claims"]
    assert opening["text"].startswith("I found 1 rule of the manual that relates to this order.")
    assert listed["text"] == f"1. {SENTENCE.rstrip('.')} (page 1)."
    [source] = reply["citations"]
    assert listed["source_ids"] == [source["source_id"]] and opening["source_ids"] == []
    assert (source["section"], source["page_start"]) == (PENSION, 1)
    assert source["book"] and "thirty years service" in source["excerpt"]
    assert reply["options"] == [PREPARE_DOCUMENT_OPTION]

    history = case.client.get(f"{API}/chat/history?document_id={case.manual}").json()
    saved = history["items"][-1]["response"]
    assert {k: saved[k] for k in ("claims", "citations", "options", "answer")} == {
        k: reply[k] for k in ("claims", "citations", "options", "answer")
    }
    # The next step is offered, and works, until the document is there.
    case.model.intent = "letter"
    prepared = case.say(reply["options"][0], conversation_id=_talk(reply))
    assert prepared["kind"] == "clarification"  # these words do not say which document
    made = case.say(REQUEST, conversation_id=_talk(reply))
    assert draft_of(case.client, made)["document_id"] == case.order
    case.model.intent = "order_rules"
    again = case.say("so which rules apply?", conversation_id=_talk(reply))
    assert again["kind"] == "answer" and again["options"] == []


def test_a_rule_that_may_not_apply_is_listed_with_what_settles_it(case: Case) -> None:
    case.model.intent = "order_rules"
    case.model.doubt = {"fits": "unsure", "question": ASKED}
    reply = case.say(HOW_MANY, order_id=case.order)
    opening, listed = (claim["text"] for claim in reply["claims"])
    assert "no rule of the manual that clearly covers" in opening and "1 rule may apply" in opening
    assert listed.startswith("1. May apply: Rule 5(1)") and listed.endswith(ASKED)

    # The officer's answer is known when the rules are looked at again.
    case.model.doubt = {}
    case.say("yes, under direct payment", conversation_id=_talk(reply))
    asked = case.model.calls(RULE_PICK_SYSTEM_PROMPT)[-1][-1].content
    assert "yes, under direct payment" in asked and HOW_MANY in asked


def test_no_rule_found_is_not_said_after_a_failure(case: Case) -> None:
    case.model.intent = "order_rules"
    case.model.no_rule = True
    reply = case.say(HOW_MANY, order_id=case.order)
    assert (reply["kind"], reply["answer"]) == ("insufficient_context", ORDER_RULES_NONE)

    case.model.busy_on = RULE_PICK_SYSTEM_PROMPT
    busy = chat(case.client, case.manual, HOW_MANY, order_id=case.order)
    assert busy.status_code == 503 and busy.json()["error"]["code"] == "LLM_BUSY"


def test_an_order_and_the_manual_are_compared_only_when_there_is_an_order(case: Case) -> None:
    def told_of_an_order() -> bool:
        system = [c for c in case.model.llm.calls if INTENT_SYSTEM_PROMPT in c[0].content][-1]
        return INTENT_ORDER_RULE in system[0].content

    case.model.intent = "order_rules"
    reply = case.say("which rules is this court order under?")
    assert not told_of_an_order()
    assert reply["kind"] == "insufficient_context"
    assert reply["answer"].endswith(ATTACH_ORDER_HINT)
    # The order itself may be the open document.
    opened = chat(case.client, case.order, "which rules of the manual is this under?").json()
    assert told_of_an_order()
    assert opened["kind"] == "answer" and opened["citations"][0]["section"] == PENSION


def test_an_order_is_attached_only_to_the_books_chat_and_only_by_its_owner(case: Case) -> None:
    refused = chat(case.client, case.order, REQUEST, order_id=case.order)
    assert refused.status_code == 422
    case.app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    stolen = chat(TestClient(case.app), case.manual, REQUEST, order_id=case.order)
    assert stolen.status_code == 404


def test_a_page_can_be_opened_by_whoever_may_read_the_document(case: Case) -> None:
    def page(document_id: str, number: int):  # type: ignore[no-untyped-def]
        return case.client.get(f"{API}/documents/{document_id}/pages/{number}")

    book = page(case.manual, 1).json()
    assert book["page"] == 1 and book["page_count"] and book["text"]
    assert "Petitioner" in page(case.order, 1).json()["text"]
    assert page(case.order, 99).status_code == page(case.manual, 9999).status_code == 404
    case.app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    assert page(case.manual, 1).status_code == 200
    assert page(case.order, 1).status_code == 404


def test_without_an_answer_the_closest_law_is_shown(case: Case) -> None:
    case.model.intent = "question"
    case.model.qa = lambda _m: qa_output(answerable=False)
    reply = case.say("What is the bonus of a pensioner?")
    assert reply["kind"] == "insufficient_context" and reply["answer"] != REFUSAL_TEXT
    assert PENSION in reply["answer"]
    assert [c["section"] for c in reply["citations"]] == [PENSION]


def test_what_the_book_contains_is_counted_not_guessed(case: Case) -> None:
    calls = len(case.model.llm.calls)
    reply = case.say("the pdf contains how many rules")
    assert reply["kind"] == "chat" and "2 laws on 2 pages" in reply["answer"]
    assert "• 2 sets of Rules" in reply["answer"] and PENSION not in reply["answer"]
    assert len(case.model.llm.calls) == calls  # no model is asked

    case.model.intent = "question"
    case.model.standalone = "How many rules are there in total in The Example Manual?"
    assert "2 laws on 2 pages" in case.say("how many rules are there in total")["answer"]
    case.model.standalone = "q"
    case.model.intent = "about_contents"
    listed = case.say("Which laws are in it?")["answer"]
    assert f"• {PENSION}" in listed and f"• {LEAVE}" in listed


@pytest.mark.parametrize(
    ("law", "kind"),
    [
        ("Odisha Education Act, 1969", "Acts"),
        ("Colleges etc. Grant-in-Aid Order, 1994 [Repealed]", "Orders"),
        ("Orders under the Retirement Benefit Rules, 1981", _OTHER_KINDS),
        ("Circulars and Notifications", _OTHER_KINDS),
    ],
)
def test_the_kind_of_a_law_is_read_from_its_title(law: str, kind: str) -> None:
    assert _kind(law) == kind


def test_the_model_is_given_every_law_of_the_book_to_judge(case: Case) -> None:
    case.model.intent = "question"
    asked: list[str] = []

    def answer(messages):  # type: ignore[no-untyped-def]
        asked.append(messages[-1].content)
        return qa_output(answer="Thirty years.", citations=["S1"])

    case.model.qa = answer
    assert case.say("Which rule gives full pension?")["kind"] == "answer"
    listed = asked[-1].split("Laws among the sources:")[1]
    assert PENSION in listed and LEAVE in listed
    limited = [c for c in case.model.llm.constraints if c is not None][-1]
    assert next(iter(limited.model_fields)) == "laws"

    response = chat(case.client, case.order, "What does the order direct?")
    assert response.json()["kind"] == "answer"
    assert "Laws among the sources" not in asked[-1]  # an uploaded PDF is read as before
