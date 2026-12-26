"""A question asked beside the open draft is answered as in the chat, from the manual and the court
order, and changes nothing in the document. The model is faked; the cases are invented."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.llm.base import LLMMessage
from app.prompt import DRAFT_ANSWER_SYSTEM_PROMPT, INTENT_SYSTEM_PROMPT
from app.services.shortcuts import opens_a_question
from tests.helpers import API, qa_output, system_of
from tests.test_attached_orders import REQUEST, Case
from tests.test_format_detection import change, draft_of
from tests.test_rules_in_letters import PENSION

ASKED = "What is the rule on full pension?"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


class Editor(Case):
    """An officer with an open draft, made from an attached order unless told otherwise."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.read: list[str] = []  # what each answer was written from
        self.model.qa = self._answer

    def _answer(self, messages: Sequence[LLMMessage]) -> BaseModel:
        self.read.append(messages[-1].content)
        return qa_output(answer="After thirty years.", citations=["S1"])

    def draft(self, *, with_order: bool = True) -> dict:  # type: ignore[type-arg]
        extra = {"order_id": self.order} if with_order else {}
        found = draft_of(self.client, self.say(REQUEST, **extra))
        self.model.intent, self.model.standalone = "question", ASKED
        return found

    def ask(self, draft: dict, message: str, **extra: object) -> dict:  # type: ignore[type-arg]
        response = self.client.post(
            f"{API}/drafts/{draft['id']}/messages",
            json={"revision": draft["revision"], "message": message, **extra},
        )
        assert response.status_code == 200, response.text
        return response.json()  # type: ignore[no-any-return]

    def tried_to_change(self) -> int:
        return len(self.model.calls(DRAFT_ANSWER_SYSTEM_PROMPT))


@pytest.fixture
def editor(engine: Engine, tmp_path: Path) -> Editor:
    return Editor(tmp_path)


@pytest.mark.parametrize("with_order", [True, False])
def test_a_rule_is_explained_from_the_manual(editor: Editor, with_order: bool) -> None:
    draft = editor.draft(with_order=with_order)
    # Even a model that would write the rule into the document is not given the chance.
    editor.model.changes = [change("add", "P1", "That, the rule says thirty years.")]
    reply = editor.ask(draft, ASKED)
    assert reply["answer"] == "After thirty years." and reply["interpreted_as"] is None
    [cited] = reply["citations"]
    assert cited["document_id"] == editor.manual and cited["page_start"] >= 1
    assert reply["claims"][0]["source_ids"] == [cited["source_id"]]
    assert PENSION in editor.read[0]
    assert reply["draft"] == draft and editor.tried_to_change() == 0


def test_a_question_about_the_case_is_answered_from_the_order(editor: Editor) -> None:
    draft = editor.draft()
    reply = editor.ask(draft, "What did the court direct?")
    assert reply["citations"][0]["document_id"] == editor.order
    assert "Petitioner" in editor.read[0] and PENSION not in editor.read[0]
    assert reply["interpreted_as"] == ASKED


def test_what_the_first_place_does_not_hold_is_looked_up_in_the_other(editor: Editor) -> None:
    draft = editor.draft()

    def only_in_the_manual(messages: Sequence[LLMMessage]) -> BaseModel:
        if PENSION in messages[-1].content:
            return qa_output(answer="After thirty years.", citations=["S1"])
        return qa_output(answerable=False)

    editor.model.qa = only_in_the_manual
    reply = editor.ask(draft, "What did the court say about full pension?")
    assert reply["citations"][0]["document_id"] == editor.manual


def test_the_rules_the_order_comes_under_are_listed(editor: Editor) -> None:
    draft = editor.draft()
    editor.model.intent = "order_rules"
    reply = editor.ask(draft, "Which rules does this order come under?")
    assert reply["citations"] and "\n1. " in reply["answer"]


def test_a_follow_up_is_understood_from_what_was_said_beside_the_draft(editor: Editor) -> None:
    draft = editor.draft()
    said = [{"asked": ASKED, "answer": "After thirty years."}]
    editor.ask(draft, "and for a lecturer?", earlier=said)
    [call] = [c for c in editor.model.llm.calls if system_of(c).startswith(INTENT_SYSTEM_PROMPT)][
        -1:
    ]
    assert f"User: {ASKED}\nAssistant: After thirty years." in call[-1].content


def test_a_change_is_still_a_change(editor: Editor) -> None:
    draft = editor.draft()
    editor.model.changes = [change("add", "P1", "That, the claim was received late.")]
    reply = editor.ask(draft, "how about adding after paragraph 1 that the claim was late")
    assert reply["draft"]["revision"] == draft["revision"] + 1
    assert reply["citations"] == [] and editor.read == []


def test_a_request_that_opens_like_a_question_is_tried_as_a_change(editor: Editor) -> None:
    draft = editor.draft()
    editor.model.intent = "letter_edit"
    editor.model.changes = [change("add", "P1", "That, the claim was received late.")]
    reply = editor.ask(draft, "Where paragraph 1 ends, add that the claim was received late")
    assert reply["draft"]["revision"] == draft["revision"] + 1


def test_a_question_in_other_words_is_answered_when_there_is_nothing_to_change(
    editor: Editor,
) -> None:
    draft = editor.draft()
    reply = editor.ask(draft, "Is a lecturer entitled to full pension?")
    assert editor.tried_to_change() == 1
    assert reply["citations"] and reply["draft"] == draft


def test_what_is_not_found_is_said_and_another_subject_gets_help(editor: Editor) -> None:
    draft = editor.draft()
    editor.model.qa = lambda _messages: qa_output(answerable=False)
    assert "could not tell what to change" not in editor.ask(draft, ASKED)["answer"]
    editor.model.intent = "off_topic"
    unclear = editor.ask(draft, "What is the weather today?")
    assert "could not tell what to change" in unclear["answer"] and unclear["citations"] == []


def test_the_calls_are_kept_with_the_draft_and_not_as_a_chat(
    editor: Editor, engine: Engine
) -> None:
    draft = editor.draft()
    count = text("SELECT count(*) FROM messages")
    with engine.connect() as conn:
        before = conn.scalar(count)
    editor.ask(draft, ASKED)
    with engine.connect() as conn:
        assert conn.scalar(count) == before
        kinds = conn.scalars(
            text("SELECT kind FROM generations WHERE draft_id = :id ORDER BY created_at"),
            {"id": draft["id"]},
        ).all()
    assert {"intent", "qa"} <= set(kinds)


def test_too_long_a_talk_or_someone_else_s_draft_is_refused(editor: Editor) -> None:
    draft = editor.draft()
    said = [{"asked": "a?", "answer": "b"}] * 4
    url = f"{API}/drafts/{draft['id']}/messages"
    body = {"revision": 1, "message": ASKED}
    assert editor.client.post(url, json={**body, "earlier": said}).status_code == 422
    unknown = url.replace(draft["id"], "00000000-0000-0000-0000-000000000000")
    assert editor.client.post(unknown, json=body).status_code == 404


@pytest.mark.parametrize(
    ("message", "is_question"),
    [
        ("What is the rule on leave salary?", True),
        ("please tell me which rule applies", True),
        ("how many years are needed for full pension", True),
        ("How about making paragraph 5 shorter?", False),
        ("What if we remove paragraph 5?", False),
        ("make paragraph 5 shorter", False),
        ("the file number is 123", False),
        ("Can you add that he was heard?", False),
        ("whatever, remove it", False),
    ],
)
def test_what_opens_like_a_question(message: str, is_question: bool) -> None:
    assert opens_a_question(message) is is_question
