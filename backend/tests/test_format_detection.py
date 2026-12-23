"""An officer asks for a document in their own words and the app works out the format, asking only
when neither the request nor the paper settles it. The model is faked; the cases are invented."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.llm.base import LLMMessage
from app.llm.fake import FakeLLM
from app.prompt import (
    APPEAL_QUESTION,
    DRAFT_EXTRACT_SYSTEM_PROMPT,
    FORMAT_PICK_SYSTEM_PROMPT,
    FORMAT_QUESTION,
    INTENT_SYSTEM_PROMPT,
    LETTER_SYSTEM_PROMPT,
    ORDINARY_LETTER_OPTION,
    QA_SYSTEM_PROMPT,
    DraftExtraction,
    FormatPick,
    IntentOutput,
    LetterModelOutput,
)
from app.services.formats import APPEAL_OPTIONS, FORMAT_OPTIONS
from tests.helpers import API, build_app, chat, qa_output, ready_document, system_of
from tests.test_drafts_api import DIRECTIONS, FACTS, ORDER, fields

PENDING = "Make the show cause affidavit, our W.A. No. 2001/2024 is pending"


class Model:
    """Answers every kind of call; tests set what it says about the format."""

    def __init__(self) -> None:
        self.intent = "letter"
        self.pick = FormatPick(format="unknown", evidence="")
        self.llm = FakeLLM(self)

    def __call__(self, messages: Sequence[LLMMessage]) -> BaseModel:
        system = system_of(messages)
        if system == INTENT_SYSTEM_PROMPT:
            return IntentOutput(intent=self.intent, standalone_question="q")  # type: ignore[arg-type]
        if system == FORMAT_PICK_SYSTEM_PROMPT:
            return self.pick
        if system == DRAFT_EXTRACT_SYSTEM_PROMPT:
            return DraftExtraction(
                document_kind="writ_petition_order", facts=FACTS, directions=DIRECTIONS
            )
        if system == LETTER_SYSTEM_PROMPT:
            return LetterModelOutput(
                working="", status="needs_info", questions=["Your name?"], segments=[], issues=[]
            )
        assert system.startswith(QA_SYSTEM_PROMPT)
        return qa_output(answerable=False)

    def calls(self, system: str) -> list[Sequence[LLMMessage]]:
        return [c for c in self.llm.calls if system_of(c) == system]


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def app(engine: Engine, tmp_path: Path, model: Model) -> FastAPI:
    return build_app(tmp_path, llm=model.llm)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def order(app: FastAPI, tmp_path: Path) -> str:
    return ready_document(app, tmp_path, ORDER)


def draft_of(client: TestClient, reply: dict) -> dict:  # type: ignore[type-arg]
    assert reply["kind"] == "draft_ready", reply
    response = client.get(f"{API}/drafts/{reply['draft']['id']}")
    assert response.status_code == 200
    return response.json()  # type: ignore[no-any-return]


def test_the_format_is_taken_from_the_officer_s_own_words(
    client: TestClient, order: str, model: Model, engine: Engine
) -> None:
    model.pick = FormatPick(
        format="show_cause_wa_pending", evidence="our W.A. No. 2001/2024 is pending"
    )
    reply = chat(client, order, PENDING).json()
    draft = draft_of(client, reply)
    assert draft["template"] == reply["draft"]["template"] == "show_cause_wa_pending"
    assert "you wrote \u201cour W.A. No. 2001/2024 is pending\u201d" in reply["answer"]
    got = fields(draft)
    assert got["wp_number"]["status"] == "found"
    assert (got["wa_number"]["value"], got["wa_number"]["status"]) == ("2001", "entered")
    assert draft["can_export"] is False  # nothing is sworn without the officer
    with engine.connect() as conn:
        kinds = set(conn.execute(text("SELECT kind FROM generations")).scalars())
    assert kinds == {"intent", "format_pick", "draft_extract"}
    # Still there after a reload.
    saved = client.get(f"{API}/chat/history?document_id={order}").json()["items"][-1]["response"]
    assert saved["draft"] == reply["draft"]


@pytest.mark.parametrize(
    ("pick", "message", "question"),
    [
        # Words that are in neither the request nor the paper prove nothing.
        ("show_cause_wa_pending", "Make the affidavit", APPEAL_QUESTION),
        ("affidavit_appeal_unknown", "Make the affidavit", APPEAL_QUESTION),
        ("unknown", "Make a letter based on this", FORMAT_QUESTION),
        # The court's direction alone does not mean a speaking order is wanted.
        ("speaking_order", "Make a letter based on this", FORMAT_QUESTION),
    ],
)
def test_an_unproved_format_is_asked_about_not_guessed(
    client: TestClient, order: str, model: Model, pick: str, message: str, question: str
) -> None:
    evidence = (
        "shall do well to take a lawful decision"
        if pick == "speaking_order"
        else "the State's writ appeal is pending"
    )
    model.pick = FormatPick(format=pick, evidence=evidence)  # type: ignore[arg-type]
    reply = chat(client, order, message).json()
    assert (reply["kind"], reply["answer"], reply["draft"]) == ("clarification", question, None)
    assert reply["options"] == list(
        APPEAL_OPTIONS if question == APPEAL_QUESTION else FORMAT_OPTIONS
    )
    assert not model.calls(DRAFT_EXTRACT_SYSTEM_PROMPT)


def test_words_that_do_not_fit_the_format_do_not_prove_it(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="show_cause_order_set_aside", evidence="Make the affidavit")
    assert chat(client, order, "Make the affidavit").json()["answer"] == APPEAL_QUESTION


def test_one_click_settles_the_format_without_asking_the_model_again(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit for W.A. No. 2001/2024").json()
    option = next(o for o, t in FORMAT_OPTIONS.items() if t == "show_cause_wa_pending_rules")
    second = chat(client, order, option, conversation_id=first["conversation_id"]).json()
    draft = draft_of(client, second)
    assert draft["template"] == "show_cause_wa_pending_rules"
    assert fields(draft)["wa_number"]["value"] == "2001"  # from the first message
    assert fields(draft)["rules_relied_on"]["status"] == "check"
    assert len(model.calls(FORMAT_PICK_SYSTEM_PROMPT)) == 1
    assert len(model.calls(INTENT_SYSTEM_PROMPT)) == 1


def test_a_typed_answer_is_read_together_with_the_request(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit").json()
    model.pick = FormatPick(format="show_cause_order_set_aside", evidence="set aside in appeal")
    second = chat(
        client, order, "it was set aside in appeal", conversation_id=first["conversation_id"]
    ).json()
    assert draft_of(client, second)["template"] == "show_cause_order_set_aside"
    asked = next(m.content for m in model.calls(FORMAT_PICK_SYSTEM_PROMPT)[-1] if m.role == "user")
    assert "Make the affidavit\nit was set aside in appeal" in asked


def test_a_question_in_reply_is_answered_as_a_question(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit").json()
    model.intent, model.pick = "question", FormatPick(format="not_a_request", evidence="")
    reply = chat(
        client, order, "What did the court say?", conversation_id=first["conversation_id"]
    ).json()
    assert reply["kind"] == "insufficient_context"


def test_an_ordinary_letter_still_works(client: TestClient, order: str, model: Model) -> None:
    model.pick = FormatPick(format="ordinary_letter", evidence="")
    asked = "Write to the Principal for the service book"
    assert chat(client, order, asked).json()["kind"] == "letter_needs_info"

    # ... also when it is the answer to the question; the first request is not lost.
    model.pick = FormatPick(format="unknown", evidence="")
    first = chat(client, order, asked).json()
    reply = chat(
        client, order, ORDINARY_LETTER_OPTION, conversation_id=first["conversation_id"]
    ).json()
    assert reply["kind"] == "letter_needs_info"
    sent = "\n".join(m.content for m in model.calls(LETTER_SYSTEM_PROMPT)[-1])
    assert asked in sent


def test_a_letter_from_any_other_pdf_never_costs_an_extra_call(
    app: FastAPI, client: TestClient, tmp_path: Path, model: Model
) -> None:
    policy = ready_document(app, tmp_path)
    assert chat(client, policy, "Write a leave application").json()["kind"] == "letter_needs_info"
    assert not model.calls(FORMAT_PICK_SYSTEM_PROMPT)


def test_naming_the_document_is_enough_even_if_it_was_taken_for_a_question(
    client: TestClient, order: str, model: Model
) -> None:
    model.intent = "question"
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    reply = chat(client, order, "I need the speaking order for this case").json()
    draft = draft_of(client, reply)
    assert draft["template"] == "speaking_order"
    assert fields(draft)["decision"]["value"] is None  # the officer decides


def test_a_wrong_format_is_changed_without_losing_anything(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    draft = draft_of(client, chat(client, order, "Write the speaking order").json())
    saved = client.patch(
        f"{API}/drafts/{draft['id']}",
        json={"revision": draft["revision"], "fields": {"petitioner_pronoun": "she"}},
    ).json()
    changed = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": saved["revision"], "template": "show_cause_order_set_aside"},
    )
    assert changed.status_code == 200, changed.text
    got = fields(changed.json())
    assert changed.json()["template"] == "show_cause_order_set_aside"
    assert got["petitioner_pronoun"]["value"] == "she"
    assert got["wp_number"]["status"] == "found"
    assert got["contemnor_label"]["value"] == "Opp. Party"  # the new format's usual wording
    assert changed.json()["directions"] == draft["directions"]
    assert len(model.calls(DRAFT_EXTRACT_SYSTEM_PROMPT)) == 1

    stale = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": draft["revision"], "template": "speaking_order"},
    )
    assert stale.status_code == 409
    unknown = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": changed.json()["revision"], "template": "no_such"},
    )
    assert unknown.status_code == 422


def test_reading_again_keeps_the_usual_wording_to_confirm(
    client: TestClient, order: str, model: Model
) -> None:
    draft = client.post(
        f"{API}/drafts", json={"document_id": order, "template": "speaking_order"}
    ).json()
    again = client.post(
        f"{API}/drafts/{draft['id']}/reread", json={"revision": draft["revision"]}
    ).json()
    assert fields(again)["reasons"]["status"] == "check"
    assert fields(again)["reasons"]["value"] == fields(draft)["reasons"]["value"]
