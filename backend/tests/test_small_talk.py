"""Messages that are not about what the document says: greetings, help, off-topic and tricks."""

import json
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.prompt import CHAT_REPLIES, ChatIntent, Intent
from app.services.shortcuts import match_shortcut
from app.services.suggestions import suggest_topics
from app.services.transcript import HistoryItem, without_small_talk
from tests.helpers import API, build_app, chat, fake_llm, ready_document, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf
from tests.test_chat_history import letters_in_order
from tests.test_qa import extractive, reply

CASES = [
    json.loads(line)
    for line in (Path(__file__).parents[1] / "eval/routing.jsonl")
    .read_text(encoding="utf-8")
    .splitlines()
]
BODY = (
    "Residents must follow these rules at all times and report any problem to the Secretary "
    "within seven days, in writing, so that the committee can decide what to do next. "
)
SECTIONS = [
    ["1. Purpose and scope", BODY * 2],
    ["2. Parking", "Each flat may park one vehicle in the marked bay only. " + BODY * 2],
]


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events CASCADE"))
        conn.execute(text("TRUNCATE documents CASCADE"))


def no_model():  # type: ignore[no-untyped-def]
    def fail(_messages: object) -> str:
        raise AssertionError("a model was called")

    return fake_llm(intent=fail)


# --- pure rules ---


def test_every_kind_of_small_talk_has_a_reply() -> None:
    assert set(CHAT_REPLIES) == set(get_args(ChatIntent))
    assert {c["intent"] for c in CASES} == set(get_args(Intent))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["message"])
def test_a_shortcut_never_contradicts_the_routing_set(case: dict[str, str]) -> None:
    assert match_shortcut(case["message"], awaiting_reply=False) in (None, case["intent"])


@pytest.mark.parametrize("message", ["hi", "Hiiii!!", "HELLO :)", "hey there"])
def test_greetings_are_recognised_however_they_are_typed(message: str) -> None:
    assert match_shortcut(message, awaiting_reply=True) == "greeting"


@pytest.mark.parametrize("message", ["hi, what is the late fee?", "hi-tech lab rules", "why", "no"])
def test_anything_more_than_a_known_phrase_is_not_a_shortcut(message: str) -> None:
    assert match_shortcut(message, awaiting_reply=False) is None


def test_ok_may_be_an_answer_when_we_asked_something() -> None:
    assert match_shortcut("ok", awaiting_reply=False) == "thanks"
    assert match_shortcut("ok", awaiting_reply=True) is None


def test_topics_are_top_level_headings_without_boilerplate() -> None:
    labels = [
        "NORTHSTAR INSTITUTE",
        None,
        "1. Purpose, scope and definitions; 2. Attendance requirements",
        "2. Attendance requirements; 2.1 Entitlement",
        "3. Examination eligibility; 4. Leave; 5. Fees",
    ]
    assert suggest_topics(labels) == [
        "Attendance requirements",
        "Examination eligibility",
        "Leave",
    ]
    assert suggest_topics(["OVERVIEW", None]) == []


def test_small_talk_is_removed_together_with_its_message() -> None:
    asked = HistoryItem("user", None, "Write a letter")
    needs = HistoryItem("assistant", "letter_needs_info", "Your name?")
    noise = [HistoryItem("user", None, "thanks"), HistoryItem("assistant", "chat", "Welcome!")]
    assert without_small_talk([asked, needs, *noise]) == [asked, needs]


# --- through the API ---


def test_hi_gets_a_greeting_without_any_model_call(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=no_model())
    client = TestClient(app)
    document_id = ready_document(app, tmp_path, SECTIONS)

    body = chat(client, document_id, "hi").json()

    assert body["kind"] == "chat"
    assert "policy.pdf" in body["answer"]
    assert body["options"] == ["Parking"]
    assert body["citations"] == []
    saved = client.get(f"{API}/chat/history", params={"document_id": document_id}).json()
    assert saved["items"][1]["response"] == body


def test_picking_a_suggested_topic_searches_without_routing(engine: Engine, tmp_path: Path) -> None:
    def fail(_messages: object) -> str:
        raise AssertionError("the router was called")

    app = build_app(tmp_path, llm=fake_llm(extractive, intent=fail))
    document_id = ready_document(app, tmp_path, SECTIONS)

    body = chat(TestClient(app), document_id, "Parking").json()

    assert body["kind"] == "answer"
    assert body["interpreted_as"] is None


def test_questions_about_the_files_use_our_records(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(intent="about_files"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    pages = len(LEAVE_POLICY)

    only = chat(client, document_id, "how many pages?").json()["answer"]
    upload(client, make_pdf(SECTIONS, tmp_path / "b.pdf").read_bytes(), "bylaws.pdf")
    both = chat(client, document_id, "which files do I have?").json()["answer"]

    assert f"policy.pdf ({pages} page" in only
    assert "only document" in only
    assert "2 documents" in both
    assert "bylaws.pdf" in both


@pytest.mark.parametrize(
    ("message", "about_the_whole_book"),
    [
        ("the pdf contains how many rules", True),
        ("the uploaded document contains how many rules", True),
        ("How many acts and rules are there in this rule book?", True),
        ("how many laws does the manual have", True),
        ("how many rules are in the Tribunal Rules", False),
        ("how many rules on leave are in the manual", False),
    ],
)
def test_a_count_of_the_whole_book_is_told_from_one_about_a_subject(
    message: str, about_the_whole_book: bool
) -> None:
    found = match_shortcut(message, awaiting_reply=False)
    assert found == ("about_contents" if about_the_whole_book else None)


def test_an_uploaded_pdf_is_searched_for_what_it_contains(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    body = chat(TestClient(app), ready_document(app, tmp_path), "the pdf contains how many rules")
    assert body.json()["kind"] == "answer"


def test_the_limits_reply_shows_real_numbers(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(intent="help_limits"), limit_chat_per_day=7)
    document_id = ready_document(app, tmp_path)
    answer = chat(TestClient(app), document_id, "how many messages are left?").json()["answer"]
    assert "6 of 7 messages" in answer


def test_off_topic_is_friendly_only_when_the_document_has_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    refusing = fake_llm(reply(answerable=False, answer=""), intent="off_topic")
    app = build_app(tmp_path, llm=refusing)
    document_id = ready_document(app, tmp_path)
    body = chat(TestClient(app), document_id, "What is the capital of France?").json()
    assert body["kind"] == "chat"
    assert "outside what I can help with" in body["answer"]

    # A wrong "off topic" guess must not hide an answer that is in the document.
    app = build_app(tmp_path, llm=fake_llm(extractive, intent="off_topic"))
    body = chat(TestClient(app), document_id, "How many days of annual leave?").json()
    assert body["kind"] == "answer"


def test_thanks_in_the_middle_does_not_lose_the_letter(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(letter=letters_in_order(), intent="letter"))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    first = chat(client, document_id, "Write a leave letter").json()
    conversation = first["conversation_id"]
    assert first["kind"] == "letter_needs_info"

    assert chat(client, document_id, "thanks", conversation_id=conversation).json()["kind"] == (
        "chat"
    )
    final = chat(client, document_id, "I am Asha", conversation_id=conversation).json()
    assert final["kind"] == "letter_ready"
