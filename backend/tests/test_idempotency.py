"""PR B: a chat POST resent with the same Idempotency-Key is answered once."""

import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.core.errors import ProviderBusy
from app.llm.base import LLMMessage
from app.prompt import AnswerClaim
from tests.helpers import (
    API,
    OWNER,
    build_app,
    count,
    fake_llm,
    qa_calls,
    qa_output,
    ready_document,
)

ANSWER = qa_output(
    claims=[AnswerClaim(kind="fact", text="Annual leave is 20 days.", citations=["S1"])]
)
QUESTION = "How many days of annual leave?"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, idempotency_keys, rate_events CASCADE"))


def post(client: TestClient, document_id: str, key: str | None, message: str = QUESTION):  # type: ignore[no-untyped-def]
    headers = {"Idempotency-Key": key} if key is not None else {}
    return client.post(
        f"{API}/chat", json={"document_id": document_id, "message": message}, headers=headers
    )


def keys(engine: Engine) -> list[tuple[str, str]]:
    with engine.connect() as conn:
        return [
            (r.key, r.state) for r in conn.execute(text("SELECT key, state FROM idempotency_keys"))
        ]


def test_a_repeat_returns_the_first_answer_without_a_second_model_call(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(lambda _m: ANSWER)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    first = post(client, document_id, "key-1")
    charged = count(engine, "rate_events")
    second = post(client, document_id, "key-1")

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    assert "Idempotent-Replayed" not in first.headers
    assert len(qa_calls(llm)) == 1
    assert count(engine, "messages") == 2  # one question, one answer
    assert count(engine, "rate_events") == charged  # the repeat is not charged
    assert keys(engine) == [("key-1", "done")]


def test_without_a_key_every_post_runs(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(lambda _m: ANSWER)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    post(client, document_id, None)
    post(client, document_id, None)
    assert len(qa_calls(llm)) == 2
    assert keys(engine) == []


def test_a_key_reused_for_a_different_request_is_refused(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(lambda _m: ANSWER))
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    post(client, document_id, "key-1")
    reused = post(client, document_id, "key-1", message="Something else entirely?")
    assert reused.status_code == 422
    assert reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_keys_are_per_user(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(lambda _m: ANSWER))
    document_id = ready_document(app, tmp_path)
    post(TestClient(app), document_id, "key-1")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT user_id FROM idempotency_keys")) == OWNER


def test_a_repeat_while_the_first_is_running_gets_409_with_retry_after(
    engine: Engine, tmp_path: Path
) -> None:
    started, release = threading.Event(), threading.Event()

    def slow(_m: Sequence[LLMMessage]) -> BaseModel:
        started.set()
        release.wait(10)
        return ANSWER

    llm = fake_llm(slow)
    app = build_app(tmp_path, llm=llm)
    document_id = ready_document(app, tmp_path)
    results: dict[str, int] = {}
    first = threading.Thread(
        target=lambda: results.update(first=post(TestClient(app), document_id, "key-1").status_code)
    )
    first.start()
    assert started.wait(10)

    repeat = post(TestClient(app), document_id, "key-1")
    release.set()
    first.join(10)

    assert repeat.status_code == 409
    assert repeat.json()["error"]["code"] == "REQUEST_IN_PROGRESS"
    assert 1 <= int(repeat.headers["Retry-After"]) <= 10
    assert results["first"] == 200
    assert len(qa_calls(llm)) == 1
    assert post(TestClient(app), document_id, "key-1").headers["Idempotent-Replayed"] == "true"


def test_concurrent_identical_posts_make_one_model_call(engine: Engine, tmp_path: Path) -> None:
    def slowish(_m: Sequence[LLMMessage]) -> BaseModel:
        time.sleep(0.3)
        return ANSWER

    llm = fake_llm(slowish)
    app = build_app(tmp_path, llm=llm)
    document_id = ready_document(app, tmp_path)
    barrier = threading.Barrier(4)
    codes: list[int] = []
    lock = threading.Lock()

    def send() -> None:
        client = TestClient(app)
        barrier.wait()
        code = post(client, document_id, "key-1").status_code
        with lock:
            codes.append(code)

    threads = [threading.Thread(target=send) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)

    assert len(qa_calls(llm)) == 1
    assert sorted(codes).count(200) >= 1
    assert set(codes) <= {200, 409}


def test_a_failed_request_releases_its_key_so_a_retry_runs(engine: Engine, tmp_path: Path) -> None:
    failures = [ProviderBusy()]

    def flaky(_m: Sequence[LLMMessage]) -> BaseModel:
        if failures:
            raise failures.pop()
        return ANSWER

    llm = fake_llm(flaky)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    assert post(client, document_id, "key-1").status_code == 503
    assert keys(engine) == []
    retry = post(client, document_id, "key-1")
    assert retry.status_code == 200
    assert "Idempotent-Replayed" not in retry.headers


def test_a_key_whose_request_died_is_taken_over_after_its_lease(
    engine: Engine, tmp_path: Path
) -> None:
    llm = fake_llm(lambda _m: ANSWER)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    post(client, document_id, "key-1")
    # Make it look like a request that claimed the key and then its process died.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE idempotency_keys SET state = 'in_progress', response = NULL, "
                "status_code = NULL, locked_until = now() - interval '1 second'"
            )
        )

    takeover = post(client, document_id, "key-1")
    assert takeover.status_code == 200
    assert len(qa_calls(llm)) == 2  # the documented, rare cost of a takeover
    assert keys(engine) == [("key-1", "done")]


def test_an_expired_key_is_treated_as_new(engine: Engine, tmp_path: Path) -> None:
    llm = fake_llm(lambda _m: ANSWER)
    app = build_app(tmp_path, llm=llm)
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    post(client, document_id, "key-1")
    with engine.begin() as conn:
        conn.execute(text("UPDATE idempotency_keys SET expires_at = now() - interval '1 second'"))

    again = post(client, document_id, "key-1", message="A new question?")
    assert again.status_code == 200
    assert "Idempotent-Replayed" not in again.headers

    app.state.container.worker.housekeeping()
    assert keys(engine) == [("key-1", "done")]  # the new one is not expired


def test_housekeeping_removes_expired_keys(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, llm=fake_llm(lambda _m: ANSWER))
    document_id = ready_document(app, tmp_path)
    post(TestClient(app), document_id, "key-1")
    with engine.begin() as conn:
        conn.execute(text("UPDATE idempotency_keys SET expires_at = now() - interval '1 second'"))
    app.state.container.worker.housekeeping()
    assert keys(engine) == []


@pytest.mark.parametrize("bad", ["", "x" * 201])
def test_an_invalid_key_is_rejected(engine: Engine, tmp_path: Path, bad: str) -> None:
    app = build_app(tmp_path, llm=fake_llm(lambda _m: ANSWER))
    document_id = ready_document(app, tmp_path)
    assert post(TestClient(app), document_id, bad).status_code == 422
