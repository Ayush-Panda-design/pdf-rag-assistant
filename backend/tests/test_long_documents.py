"""A rulebook of thousands of chunks on a limited AI key: every part is saved, sending is paced
to the per-minute limit, and a spent daily quota pauses the job instead of failing it."""

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from sqlalchemy import Engine, text

from app.core.errors import AppError, ProviderBusy, ProviderQuotaExhausted
from app.core.pacing import MinutePacer
from app.core.provider_errors import translate_provider_error
from app.core.retry import retry_call
from app.rag.fake_embedder import FakeEmbedder
from app.rag.gemini_embedder import _wait_for
from app.rag.gemini_keys import limit_reset
from app.services.storage_cleanup import _CHECKPOINT_KEY
from app.workflow.steps import embed_part, output_key
from tests.conftest import DIM
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf

# --- pacing and waiting -----------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_the_pacer_never_exceeds_the_limit_in_any_minute() -> None:
    clock = Clock()
    pacer = MinutePacer(90, clock=clock, sleep=clock.sleep)
    sent: list[float] = []
    for _ in range(30):
        pacer.acquire(30)
        sent.append(clock.now)
    assert sent[:3] == [0.0, 0.0, 0.0]  # a short document is not slowed down
    assert all(sum(start <= t < start + 60 for t in sent) * 30 <= 90 for start in sent)
    assert sent[-1] < 10 * 62  # and it uses the whole allowance


def test_the_pacer_can_be_off_and_lets_an_oversized_batch_through() -> None:
    clock = Clock()
    off = MinutePacer(0, clock=clock, sleep=clock.sleep)
    for _ in range(100):
        off.acquire(30)
    small = MinutePacer(10, clock=clock, sleep=clock.sleep)
    small.acquire(30)
    assert clock.now == 0.0


def _refusal(quota_id: str, delay: str) -> genai_errors.APIError:
    details = [
        {
            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
            "violations": [{"quotaId": quota_id}],
        },
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
    ]
    return genai_errors.APIError(
        429,
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Quota",
                "details": details,
            }
        },
    )


def test_a_minute_limit_waits_as_long_as_google_asks() -> None:
    busy = translate_provider_error(_refusal("EmbedContentRequestsPerMinutePerProject", "37.5s"))
    assert isinstance(busy, ProviderBusy) and busy.retry_after == 37.5
    waits: list[float] = []
    outcomes: list[object] = [busy, ProviderBusy(), "ok"]

    def call() -> object:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    retry_call(call, retries=6, is_retryable=lambda _: True, wait_for=_wait_for, sleep=waits.append)
    assert waits == [0.0, 61.0]  # its own quota: the key manager waits; else a whole minute
    assert limit_reset(busy) == 38.5
    assert limit_reset(ProviderBusy(retry_after=9000)) == 120.0
    assert _wait_for(ProviderQuotaExhausted()) is None


def test_a_daily_limit_is_told_apart_from_a_minute_limit() -> None:
    spent = translate_provider_error(_refusal("EmbedContentRequestsPerDayPerProject", "40s"))
    assert isinstance(spent, ProviderQuotaExhausted)


def test_the_storage_sweep_recognises_a_part_checkpoint() -> None:
    key = output_key("0" * 8 + "-0000-0000-0000-" + "0" * 12, embed_part(4680), 12)
    assert _CHECKPOINT_KEY.match(key)


# --- the job ----------------------------------------------------------------------------------


class Scripted(FakeEmbedder):
    """Raises the queued error for a call, if there is one, else embeds."""

    def __init__(self) -> None:
        super().__init__(dimension=DIM)
        self.script: list[AppError | None] = []
        self.embedded: list[str] = []

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.script and (error := self.script.pop(0)) is not None:
            raise error
        self.embedded.extend(texts)
        return super().embed_documents(texts)


@pytest.fixture(autouse=True)
def _empty_tables(request: pytest.FixtureRequest) -> None:
    if "app" in request.fixturenames:
        engine: Engine = request.getfixturevalue("engine")
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    # Small chunks, each its own part, so a three-page PDF behaves like a rulebook.
    yield build_app(tmp_path, embedding_batch_size=1, chunk_size_chars=100, chunk_overlap_chars=0)


@pytest.fixture
def embedder(app: FastAPI) -> Scripted:
    scripted = Scripted()
    app.state.container.processor._embedder = scripted
    return scripted


@pytest.fixture
def document(app: FastAPI, tmp_path: Path) -> str:
    created = upload(TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "rules.pdf").read_bytes())
    return str(created["id"])


def view(app: FastAPI, document_id: str) -> dict[str, Any]:
    body: dict[str, Any] = TestClient(app).get(f"{API}/documents/{document_id}").json()
    listed = TestClient(app).get(f"{API}/documents").json()
    assert body in listed  # the list and the single view agree
    return body


def job(engine: Engine) -> Any:
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM jobs")).one()


def resume_now(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET available_at = now() - interval '1 second'"))


def test_a_spent_daily_quota_pauses_and_later_carries_on_from_the_last_part(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    worker = app.state.container.worker
    embedder.script = [None, None, None, ProviderQuotaExhausted()]
    assert worker.run_once() is True

    paused = job(engine)
    assert paused.status == "queued" and paused.available_at is not None
    assert paused.progress_done == 3 and paused.progress_total > 4
    shown = view(app, document)
    assert shown["status"] == "processing" and shown["error"] is None
    assert shown["progress"] == {"percent": 300 // paused.progress_total, "paused": True}
    assert worker.run_once() is False  # not before its time

    resume_now(engine)
    assert worker.run_once() is True
    shown = view(app, document)
    assert shown["status"] == "ready" and shown["progress"] is None
    assert len(embedder.embedded) == len(set(embedder.embedded)) == paused.progress_total
    with engine.connect() as conn:
        stored = conn.execute(
            text("SELECT indexed_text, embedding FROM chunks ORDER BY chunk_index")
        ).all()
    assert len(stored) == paused.progress_total
    for row in stored:  # each saved part went back to its own chunk
        values = [float(x) for x in str(row.embedding).strip("[]").split(",")]
        assert values == pytest.approx(embedder._vector(row.indexed_text), abs=1e-5)


def test_pausing_day_after_day_never_uses_up_the_attempts(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    worker = app.state.container.worker
    for _ in range(6):  # twice JOB_MAX_ATTEMPTS
        embedder.script = [ProviderQuotaExhausted()]
        worker.run_once()
        assert job(engine).status == "queued"
        resume_now(engine)
    embedder.script = []
    worker.run_once()
    assert view(app, document)["status"] == "ready"


def test_failures_only_count_while_nothing_is_saved(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    worker = app.state.container.worker
    for _ in range(4):  # more than JOB_MAX_ATTEMPTS, but one part is saved each time
        embedder.script = [None, ProviderBusy()]
        worker.run_once()
    assert job(engine).status == "queued" and job(engine).progress_done == 4
    embedder.script = [ProviderBusy()] * 3
    for _ in range(3):  # three tries that save nothing: given up on
        worker.run_once()
    assert view(app, document)["status"] == "failed"


def test_a_job_with_no_progress_for_two_weeks_fails(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET created_at = now() - interval '15 days'"))
    embedder.script = [ProviderQuotaExhausted()]
    app.state.container.worker.run_once()
    shown = view(app, document)
    assert shown["status"] == "failed" and shown["error"] == ProviderQuotaExhausted.message


def test_a_crash_loop_is_still_stopped_but_not_for_a_job_that_moves(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    def crashed(attempts: int, progress_attempt: int) -> str:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE jobs SET status = 'running', locked_at = now() - interval '1 hour',"
                    " attempts = :a, progress_attempt = :p"
                ),
                {"a": attempts, "p": progress_attempt},
            )
        app.state.container.worker.recover()
        return str(job(engine).status)

    assert crashed(9, 8) == "queued"
    assert crashed(9, 6) == "failed"


def test_a_paused_document_does_not_hold_up_another(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str, tmp_path: Path
) -> None:
    worker = app.state.container.worker
    embedder.script = [ProviderQuotaExhausted()]
    worker.run_once()
    other = upload(
        TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "b.pdf").read_bytes(), name="b.pdf"
    )
    assert other["queued_ahead"] == 0
    assert worker.run_once() is True
    assert view(app, other["id"])["status"] == "ready"
    assert view(app, document)["progress"] == {"percent": 0, "paused": True}


def test_parts_made_by_another_model_are_not_reused(
    app: FastAPI, engine: Engine, embedder: Scripted, document: str
) -> None:
    worker = app.state.container.worker
    embedder.script = [None, None, ProviderQuotaExhausted()]
    worker.run_once()
    replacement = Scripted()
    replacement._model = "another-model"
    app.state.container.processor._embedder = replacement
    resume_now(engine)
    worker.run_once()
    assert view(app, document)["status"] == "ready"
    assert len(replacement.embedded) == job(engine).progress_total
