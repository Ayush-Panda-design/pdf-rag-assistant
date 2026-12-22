"""Per-user limits: messages, uploads and the number of documents."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.core.errors import RateLimited
from app.prompt import QAModelOutput
from app.services.rate_limit import Limit, RateLimiter
from tests.helpers import API, build_app, chat, count, fake_llm, qa_calls, qa_output, ready_document
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf


def _answer(_messages: object) -> QAModelOutput:
    return qa_output(
        parts=[],
        working="",
        answerable=False,
        answer="",
        citations=[],
        clarification="",
        options=[],
    )


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users, rate_events CASCADE"))
        conn.execute(text("TRUNCATE documents CASCADE"))


def _session_app(tmp_path: Path, **limits: object) -> FastAPI:
    return build_app(tmp_path, llm=fake_llm(_answer), auth_mode="session", **limits)


def _person(app: FastAPI, email: str) -> TestClient:
    client = TestClient(app)
    response = client.post(
        f"{API}/auth/signup", json={"email": email, "password": "blue-lantern-42"}
    )
    assert response.status_code == 200
    return client


def test_messages_over_the_limit_are_refused_before_any_ai_call(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(_answer)
    app = build_app(tmp_path, llm=llm, limit_chat_per_minute=2)
    document_id = ready_document(app, tmp_path)
    client = TestClient(app)
    assert chat(client, document_id).status_code == 200
    assert chat(client, document_id).status_code == 200
    calls_before = len(llm.calls)

    refused = chat(client, document_id)

    assert refused.status_code == 429
    error = refused.json()["error"]
    assert error["code"] == "RATE_LIMITED" and error["limit"] == "messages per minute"
    assert 1 <= error["retry_after_seconds"] <= 60
    assert refused.headers["retry-after"] == str(error["retry_after_seconds"])
    assert len(llm.calls) == calls_before and qa_calls(llm)  # nothing new was sent to the AI
    assert count(engine, "messages") == 4  # two turns saved, the refused one left no trace


def test_the_daily_message_limit_applies_too(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(_answer), limit_chat_per_day=1)
    document_id = ready_document(app, tmp_path)
    client = TestClient(app)
    assert chat(client, document_id).status_code == 200

    refused = chat(client, document_id)

    assert refused.status_code == 429
    assert refused.json()["error"]["limit"] == "messages per day"


def test_one_persons_limit_never_blocks_another(engine: Engine, tmp_path: Path) -> None:
    app = _session_app(tmp_path, limit_chat_per_minute=1)
    jane, joe = _person(app, "jane@example.com"), _person(app, "joe@example.com")
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes()
    ids = {}
    for name, client in (("jane", jane), ("joe", joe)):
        ids[name] = client.post(
            f"{API}/documents", files={"file": (f"{name}.pdf", pdf, "application/pdf")}
        ).json()["id"]
    app.state.container.worker.run_once()
    app.state.container.worker.run_once()

    assert chat(jane, ids["jane"]).status_code == 200
    assert chat(jane, ids["jane"]).status_code == 429
    assert chat(joe, ids["joe"]).status_code == 200


def test_the_number_of_documents_is_capped_and_deleting_frees_a_place(
    engine: Engine, tmp_path: Path
) -> None:
    app = _session_app(tmp_path, limit_max_documents=1)
    client = _person(app, "jane@example.com")
    first = make_pdf(LEAVE_POLICY, tmp_path / "a.pdf").read_bytes()
    created = client.post(f"{API}/documents", files={"file": ("a.pdf", first, "application/pdf")})
    assert created.status_code == 202

    other = make_pdf(
        [["Parking rules. " + "Park only in your own numbered bay. " * 8]], tmp_path / "b.pdf"
    )
    refused = client.post(
        f"{API}/documents", files={"file": ("b.pdf", other.read_bytes(), "application/pdf")}
    )

    assert refused.status_code == 403 and refused.json()["error"]["code"] == "LIMIT_REACHED"
    assert client.delete(f"{API}/documents/{created.json()['id']}").status_code == 204
    again = client.post(f"{API}/documents", files={"file": ("a.pdf", first, "application/pdf")})
    assert again.status_code == 202


def test_uploads_per_day_are_limited_but_repeats_do_not_use_them_up(
    engine: Engine, tmp_path: Path
) -> None:
    app = _session_app(tmp_path, limit_uploads_per_day=1)
    client = _person(app, "jane@example.com")
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "a.pdf").read_bytes()
    upload = lambda: client.post(  # noqa: E731
        f"{API}/documents", files={"file": ("a.pdf", pdf, "application/pdf")}
    )
    assert upload().status_code == 202
    assert upload().json()["duplicate"] is True  # the same file again costs nothing

    other = make_pdf([["Totally different text about parking rules. " * 12]], tmp_path / "b.pdf")
    refused = client.post(
        f"{API}/documents", files={"file": ("b.pdf", other.read_bytes(), "application/pdf")}
    )

    assert refused.status_code == 429 and refused.json()["error"]["limit"] == "uploads per day"


def test_the_usage_endpoint_reports_what_is_left(engine: Engine, tmp_path: Path) -> None:
    app = _session_app(tmp_path, limit_chat_per_minute=5, limit_chat_per_day=50)
    client = _person(app, "jane@example.com")
    pdf = make_pdf(LEAVE_POLICY, tmp_path / "a.pdf").read_bytes()
    document_id = client.post(
        f"{API}/documents", files={"file": ("a.pdf", pdf, "application/pdf")}
    ).json()["id"]
    app.state.container.worker.run_once()
    chat(client, document_id)

    usage = client.get(f"{API}/auth/usage").json()

    assert usage["chat_per_minute"]["used"] == 1 and usage["chat_per_minute"]["limit"] == 5
    assert usage["chat_per_day"]["used"] == 1 and usage["chat_per_day"]["limit"] == 50
    assert usage["chat_per_day"]["resets_in_seconds"] > 0
    assert usage["uploads_per_day"]["used"] == 1
    assert usage["documents"]["used"] == 1


# --- the limiter itself -----------------------------------------------------------------------


def test_events_leave_the_window_and_free_a_place(session: Session) -> None:
    clock = [datetime(2030, 1, 1, tzinfo=UTC)]
    limiter = RateLimiter(session, now=lambda: clock[0])
    limit = Limit("user:x", "chat_minute", 2, 60, "messages per minute")
    limiter.consume([limit])
    clock[0] += timedelta(seconds=20)
    limiter.consume([limit])

    with pytest.raises(RateLimited) as refused:
        limiter.consume([limit])
    assert refused.value.retry_after_seconds == 40  # the first event leaves in 40 seconds

    clock[0] += timedelta(seconds=41)
    limiter.consume([limit])  # the first event has aged out
    assert limiter.usage(limit).used == 2


def test_a_refusal_counts_nothing(session: Session) -> None:
    limiter = RateLimiter(session)
    tight = Limit("user:y", "a", 1, 60)
    loose = Limit("user:y", "b", 5, 60)
    limiter.consume([tight, loose])
    with pytest.raises(RateLimited):
        limiter.consume([tight, loose])
    assert limiter.usage(loose).used == 1
