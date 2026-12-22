"""PR 2: bulkheads in the worker. A long document cannot hold up short ones, one person cannot
take every worker, and a long job keeps its claim while it runs."""

import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.jobs.ports import Job
from app.repositories.jobs import PostgresJobQueue
from app.services.worker import Lane
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import make_pdf

RULE = "Rule {n}. Leave salary is admissible for the period of earned leave. " * 3


def pdf(path: Path, pages: int, seed: str = "") -> bytes:
    return make_pdf([[seed + RULE.format(n=n)] for n in range(pages)], path).read_bytes()


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> FastAPI:
    return build_app(tmp_path, worker_bulk_threads=1, bulk_min_pages=10)


def status(app: FastAPI, document_id: str) -> str:
    return str(TestClient(app).get(f"{API}/documents/{document_id}").json()["status"])


def test_the_worker_has_an_interactive_and_a_bulk_lane(app: FastAPI) -> None:
    assert app.state.container.worker.lanes == [
        Lane("interactive-1", 10),
        Lane("bulk-1", None),
    ]


def test_one_lane_takes_everything_when_there_are_no_bulk_threads(tmp_path: Path) -> None:
    app = build_app(tmp_path, worker_bulk_threads=0)
    assert app.state.container.worker.lanes == [Lane("interactive-1", None)]


def test_a_long_document_does_not_delay_a_short_one(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    long = upload(client, pdf(tmp_path / "long.pdf", 40))  # queued first
    short = upload(client, pdf(tmp_path / "short.pdf", 2))
    interactive, bulk = app.state.container.worker.lanes

    assert app.state.container.worker.run_once(interactive) is True
    assert (status(app, short["id"]), status(app, long["id"])) == ("ready", "processing")
    assert app.state.container.worker.run_once(interactive) is False  # long is not for it
    assert app.state.container.worker.run_once(bulk) is True
    assert status(app, long["id"]) == "ready"


def test_one_persons_running_jobs_do_not_take_every_worker(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    client = TestClient(app)
    for n in range(3):
        upload(client, pdf(tmp_path / f"a{n}.pdf", 1, seed=f"A{n} "))
    with engine.begin() as conn:  # someone else's upload, queued last
        conn.execute(
            text(
                "INSERT INTO documents (id, owner_id, filename, sha256, status, page_count)"
                " VALUES (gen_random_uuid(), 'other', 'b.pdf', 'b', 'processing', 1)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO jobs (id, document_id, kind, status, created_at)"
                " SELECT gen_random_uuid(), id, 'ingest', 'queued', now() + interval '1 minute'"
                " FROM documents WHERE owner_id = 'other'"
            )
        )
    with app.state.session_factory() as session:
        queue = PostgresJobQueue(session)
        first = queue.claim_next(max_running_per_owner=2)
        second = queue.claim_next(max_running_per_owner=2)
        third = queue.claim_next(max_running_per_owner=2)
        session.commit()
    assert first and second and third
    assert [first.owner_id, second.owner_id, third.owner_id] == [
        "demo-owner",
        "demo-owner",
        "other",
    ]


def test_a_long_job_keeps_its_claim_while_it_runs(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload(TestClient(app), pdf(tmp_path / "a.pdf", 1))
    worker = app.state.container.worker
    worker._heartbeat_seconds = 0.05
    recovered: list[int] = []

    def slow(job: Job) -> None:
        with engine.begin() as conn:  # as if it had been running far past JOB_STALE_SECONDS
            conn.execute(text("UPDATE jobs SET locked_at = now() - interval '1 hour'"))
        time.sleep(0.4)
        recovered.append(worker.recover())

    monkeypatch.setattr(worker._processor, "process", slow)
    assert worker.run_once() is True
    assert recovered == [0]  # the heartbeat refreshed the claim, so recovery left it alone


def test_a_job_whose_worker_died_is_still_recovered(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    upload(TestClient(app), pdf(tmp_path / "a.pdf", 1))
    with app.state.session_factory() as session:
        assert PostgresJobQueue(session).claim_next() is not None
        session.commit()
    with engine.begin() as conn:  # no heartbeat arrives from a dead worker
        conn.execute(text("UPDATE jobs SET locked_at = now() - interval '1 hour'"))
    assert app.state.container.worker.recover() == 1
