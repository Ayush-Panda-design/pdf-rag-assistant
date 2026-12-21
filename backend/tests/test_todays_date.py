"""The model has no clock, so every request tells it today's date in the user's time zone."""

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.dates import todays_date_line
from app.llm.base import LLMMessage
from app.prompt import LETTER_SYSTEM_PROMPT, QA_SYSTEM_PROMPT
from tests.helpers import build_app, chat, fake_llm, letter_calls, qa_calls, ready_document
from tests.test_letters import always, letter, seg, user_prompt
from tests.test_qa import extractive

# 20:00 UTC on Monday 21 December 2026 is already 01:30 on Tuesday 22 December in India.
NOW = datetime(2026, 12, 21, 20, 0, tzinfo=UTC)
UTC_LINE = "Today's date: Monday, 21 December 2026 (2026-12-21), time zone UTC."
INDIA_LINE = "Today's date: Tuesday, 22 December 2026 (2026-12-22), time zone Asia/Kolkata."


@pytest.fixture(autouse=True)
def _pinned_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.core.dates.utc_now", lambda: NOW)


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


# --- the date line ----------------------------------------------------------------------------


def test_the_date_is_the_users_own_today_not_the_servers() -> None:
    assert todays_date_line("Asia/Kolkata") == INDIA_LINE
    assert todays_date_line("America/Los_Angeles").startswith("Today's date: Monday, 21 December")


@pytest.mark.parametrize("zone", [None, "", "Not/AZone", "../../etc/passwd", "x" * 60])
def test_a_missing_or_unreal_time_zone_falls_back_to_utc(zone: str | None) -> None:
    assert todays_date_line(zone) == UTC_LINE


# --- what the model is sent -------------------------------------------------------------------


def test_a_question_carries_today_in_the_user_message_and_not_in_the_system_prompt(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(extractive)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    chat(client, document_id, "How many days of annual leave?", timezone="Asia/Kolkata")
    system, user = qa_calls(llm)[0][0].content, user_prompt(qa_calls(llm)[0])
    assert user.startswith(INDIA_LINE)
    assert "Today's date" not in system  # the system prompt stays identical on every request
    assert system.startswith(QA_SYSTEM_PROMPT)


def test_no_time_zone_means_utc(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(extractive)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    chat(client, ready_document(app, tmp_path), "How many days of annual leave?")
    assert user_prompt(qa_calls(llm)[0]).startswith(UTC_LINE)


def test_a_nonsense_time_zone_does_not_break_the_chat(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(extractive))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    assert chat(client, document_id, "How many days?", timezone="Not/AZone").status_code == 200
    assert chat(client, document_id, "How many days?", timezone="x" * 65).status_code == 422


def test_a_letter_request_carries_today_too(engine: Engine, tmp_path: Path) -> None:
    ready = letter(
        "ready",
        segments=[
            seg("DOC", "Leave requests must be made two weeks ahead.", "S1"),
            seg("USER", "I am Asha and I request leave."),
        ],
    )
    llm = fake_llm(letter=always(ready), intent="letter")
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    chat(client, ready_document(app, tmp_path), "Write a leave letter", timezone="Asia/Kolkata")
    assert user_prompt(letter_calls(llm)[0]).startswith(INDIA_LINE)


# --- the letter's own date --------------------------------------------------------------------


def dated_letter(date_text: str, extra: str = "I am Asha.") -> object:
    return letter(
        "ready",
        segments=[
            seg("USER", date_text),
            seg("DOC", "Leave requests must be made two weeks ahead.", "S1"),
            seg("USER", extra),
        ],
    )


@pytest.mark.parametrize("date_text", ["22 December 2026", "22/12/2026", "2026-12-22"])
def test_a_letter_may_be_dated_today_without_the_user_typing_the_date(
    engine: Engine, tmp_path: Path, date_text: str
) -> None:
    llm = fake_llm(letter=always(dated_letter(date_text)), intent="letter")  # type: ignore[arg-type]
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    reply = chat(
        client, ready_document(app, tmp_path), "Write a leave letter", timezone="Asia/Kolkata"
    ).json()
    assert reply["kind"] == "letter_ready"
    assert reply["answer"].startswith(date_text)


def test_the_date_line_does_not_let_an_invented_number_through(
    engine: Engine, tmp_path: Path
) -> None:
    """Only today's own digits are allowed in; a made-up figure is still refused."""
    bad = dated_letter("22 December 2026", extra="I have 9 years of service.")
    llm = fake_llm(letter=always(bad), intent="letter")  # type: ignore[arg-type]
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    reply = chat(
        client, ready_document(app, tmp_path), "Write a leave letter", timezone="Asia/Kolkata"
    ).json()
    assert reply["kind"] == "letter_rejected"


def test_the_letter_prompt_no_longer_asks_the_user_for_todays_date() -> None:
    prompt = " ".join(LETTER_SYSTEM_PROMPT.split())
    assert "The user message starts with today's date" in prompt
    assert "never ask the user for it" in prompt
    assert "ask for it" not in prompt


def test_the_question_prompt_keeps_the_date_out_of_the_documents_facts() -> None:
    prompt = " ".join(QA_SYSTEM_PROMPT.split())
    assert "It is not a fact from the document: never cite it" in prompt


def test_messages_without_a_date_are_unchanged() -> None:
    """The date is optional in the prompt builders, so older callers behave as before."""
    from app.prompt import build_qa_messages

    messages: Sequence[LLMMessage] = [
        LLMMessage(role="user", content=m.content) for m in build_qa_messages("Q?", [])
    ]
    assert "Today's date" not in messages[0].content
