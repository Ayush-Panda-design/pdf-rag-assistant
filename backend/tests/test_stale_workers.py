"""A worker whose job was recovered as stale and claimed again must not change anything the
newer attempt owns. The attempt number is a fencing token on every job and step write."""

import os
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.errors import NoExtractableText
from app.jobs.ports import JobLost
from app.rag.ports import Chunk, ExtractedPage
from app.repositories.jobs import PostgresJobQueue
from app.services.storage_cleanup import StorageReconciler
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> FastAPI:
    return build_app(tmp_path)


def rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


def make_stale(app: FastAPI, engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET locked_at = now() - interval '1 hour'"))
    assert app.state.container.worker.recover() == 1


class PausedChunker:
    """The first call (worker A) waits until released, then runs `after`; later calls run."""

    def __init__(self, inner: object, after: Callable[[], None] | None = None) -> None:
        self.inner = inner
        self.after = after
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def chunk(self, pages: Sequence[ExtractedPage], *, title: str | None = None) -> list[Chunk]:
        self.calls += 1
        if self.calls == 1:
            self.entered.set()
            assert self.release.wait(10)
            if self.after is not None:
                self.after()
        return self.inner.chunk(pages, title=title)  # type: ignore[attr-defined]


def run_stale_worker_a(app: FastAPI, engine: Engine, chunker: PausedChunker) -> None:
    """A claims and pauses in chunking; it goes stale; B claims and finishes; A resumes."""
    worker = app.state.container.worker
    app.state.container.processor._chunker = chunker
    a = threading.Thread(target=worker.run_once)
    a.start()
    assert chunker.entered.wait(10)
    make_stale(app, engine)
    assert worker.run_once() is True  # worker B, attempt 2
    chunker.release.set()
    a.join(10)
    assert not a.is_alive()


def test_a_stale_worker_that_finishes_late_changes_nothing(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    created = upload(TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())
    chunker = PausedChunker(app.state.container.processor._chunker)
    run_stale_worker_a(app, engine, chunker)

    assert rows(engine, "SELECT status, attempts FROM jobs") == [("done", 2)]
    view = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert view["status"] == "ready"
    assert rows(engine, "SELECT count(*) FROM outbox WHERE kind = 'document_ready'") == [(1,)]
    assert rows(engine, "SELECT count(*) > 0 FROM chunks") == [(True,)]

    # A wrote its chunk checkpoint under its own attempt, after B had cleaned up; nothing reads
    # it, and the sweep removes it because the job is finished.
    base = Path(app.state.settings.upload_dir)
    leftovers = sorted(p.relative_to(base).as_posix() for p in (base / "jobs").rglob("*.json"))
    assert len(leftovers) == 1 and leftovers[0].endswith("/1/chunk.json")
    old = time.time() - 3600
    os.utime(base / leftovers[0], (old, old))
    report = StorageReconciler(
        session_factory=app.state.session_factory,
        storage=app.state.container.storage,
        grace_hours=0.5,
    ).run(delete=True)
    assert report.orphans == leftovers


def test_a_stale_worker_that_fails_late_does_not_fail_the_document(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    created = upload(TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())

    def fail() -> None:
        raise NoExtractableText()

    run_stale_worker_a(app, engine, PausedChunker(app.state.container.processor._chunker, fail))

    assert rows(engine, "SELECT status, attempts, last_error FROM jobs") == [("done", 2, None)]
    view = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert view["status"] == "ready" and view["error"] is None
    assert rows(engine, "SELECT step, status FROM job_steps ORDER BY step") == [
        ("chunk", "done"),
        ("embed", "done"),
        ("extract", "done"),
    ]


def test_old_attempts_cannot_write_job_rows(app: FastAPI, engine: Engine, tmp_path: Path) -> None:
    upload(TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())
    with app.state.session_factory() as session:
        first = PostgresJobQueue(session).claim_next()
        session.commit()
    assert first is not None and first.attempts == 1
    make_stale(app, engine)
    with app.state.session_factory() as session:
        second = PostgresJobQueue(session).claim_next()
        session.commit()
    assert second is not None and second.attempts == 2

    with app.state.session_factory() as session:
        queue = PostgresJobQueue(session)
        assert queue.heartbeat(first.job_id, attempt=1) is False
        for write in (
            lambda: queue.hold(first.job_id, attempt=1),
            lambda: queue.release(first.job_id, "busy", attempt=1),
            lambda: queue.mark_failed(first.job_id, "late", attempt=1),
            lambda: queue.mark_done(first.job_id, attempt=1),
        ):
            with pytest.raises(JobLost):
                write()
        assert queue.heartbeat(second.job_id, attempt=2) is True
        queue.mark_done(second.job_id, attempt=2)
        session.commit()
    assert rows(engine, "SELECT status, attempts FROM jobs") == [("done", 2)]


def test_a_released_job_cannot_be_released_again_by_its_old_attempt(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    upload(TestClient(app), make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())
    with app.state.session_factory() as session:
        queue = PostgresJobQueue(session)
        job = queue.claim_next()
        assert job is not None
        queue.release(job.job_id, "busy", attempt=job.attempts)
        with pytest.raises(JobLost):  # queued now, not running: nobody holds it
            queue.mark_done(job.job_id, attempt=job.attempts)
