"""PR B: ingestion runs as checkpointed steps, so a retried or crashed job resumes where it
stopped instead of starting over."""

import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.errors import ProviderBusy
from app.rag.fake_embedder import FakeEmbedder
from app.rag.ports import Chunk, ExtractedPage
from app.repositories.chunks import ChunkRepository
from tests.conftest import DIM
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf


class Crash(BaseException):
    """Stands in for the process dying: nothing in the app catches it."""


class Counting:
    """Wraps the processor's loader, chunker and embedder to count calls and crash on demand."""

    def __init__(self, app: FastAPI) -> None:
        self.processor = app.state.container.processor
        self.loader, self.chunker, self.embedder = (
            self.processor._loader,
            self.processor._chunker,
            self.processor._embedder,
        )
        self.calls = {"extract": 0, "chunk": 0, "embed": 0}
        self.crash_in: str | None = None
        counter = self

        class Loader:
            def load(self, path: Path) -> list[ExtractedPage]:
                counter._hit("extract")
                return counter.loader.load(path)

        class Chunker:
            def chunk(
                self, pages: Sequence[ExtractedPage], *, title: str | None = None
            ) -> list[Chunk]:
                counter._hit("chunk")
                return counter.chunker.chunk(pages, title=title)

        class Embedder(FakeEmbedder):
            def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
                counter._hit("embed")
                return counter.embedder.embed_documents(texts)

        self.processor._loader = Loader()
        self.processor._chunker = Chunker()
        self.processor._embedder = Embedder(dimension=DIM)

    def _hit(self, step: str) -> None:
        self.calls[step] += 1
        if self.crash_in == step:
            self.crash_in = None
            raise Crash()


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(tmp_path)


@pytest.fixture
def pdf_bytes(tmp_path: Path) -> bytes:
    return make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()


def status(app: FastAPI, document_id: str) -> str:
    return str(TestClient(app).get(f"{API}/documents/{document_id}").json()["status"])


def steps(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        return {
            r.step: (r.status, r.attempts)
            for r in conn.execute(text("SELECT step, status, attempts FROM job_steps"))
        }


def requeue_crashed(app: FastAPI, engine: Engine) -> None:
    """What happens after a crash: the job is left running until recovery requeues it."""
    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET locked_at = now() - interval '1 hour'"))
    assert app.state.container.worker.recover() == 1


@pytest.mark.parametrize(
    ("crash_in", "expected_calls"),
    [
        ("chunk", {"extract": 1, "chunk": 2, "embed": 1}),
        ("embed", {"extract": 1, "chunk": 1, "embed": 2}),
    ],
)
def test_a_crashed_job_resumes_at_the_step_that_crashed(
    app: FastAPI,
    engine: Engine,
    pdf_bytes: bytes,
    crash_in: str,
    expected_calls: dict[str, int],
) -> None:
    created = upload(TestClient(app), pdf_bytes)
    counting = Counting(app)
    counting.crash_in = crash_in
    worker = app.state.container.worker

    with pytest.raises(Crash):
        worker.run_once()
    assert status(app, created["id"]) == "processing"

    requeue_crashed(app, engine)
    assert worker.run_once() is True
    assert status(app, created["id"]) == "ready"
    assert counting.calls == expected_calls
    assert steps(engine)[crash_in] == ("done", 2)


def test_a_crash_while_storing_reuses_every_step(
    app: FastAPI, engine: Engine, pdf_bytes: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = upload(TestClient(app), pdf_bytes)
    counting = Counting(app)
    original = ChunkRepository.replace_for_document
    crashed: list[bool] = []

    def crash_once(self: ChunkRepository, **kwargs: Any) -> None:
        if not crashed:
            crashed.append(True)
            raise Crash()
        original(self, **kwargs)

    monkeypatch.setattr(ChunkRepository, "replace_for_document", crash_once)
    worker = app.state.container.worker
    with pytest.raises(Crash):
        worker.run_once()

    requeue_crashed(app, engine)
    worker.run_once()
    assert status(app, created["id"]) == "ready"
    assert counting.calls == {"extract": 1, "chunk": 1, "embed": 1}


def test_a_provider_failure_retries_only_the_embedding(
    app: FastAPI, engine: Engine, pdf_bytes: bytes
) -> None:
    created = upload(TestClient(app), pdf_bytes)
    counting = Counting(app)
    real_embed = counting.embedder.embed_documents
    failures = [ProviderBusy()]

    def flaky(texts: Sequence[str]) -> list[list[float]]:
        if failures:
            raise failures.pop()
        return real_embed(texts)

    counting.embedder.embed_documents = flaky  # type: ignore[method-assign]
    worker = app.state.container.worker
    worker.run_once()  # released for another attempt
    assert steps(engine)["embed"] == ("failed", 1)
    worker.run_once()

    assert status(app, created["id"]) == "ready"
    assert counting.calls == {"extract": 1, "chunk": 1, "embed": 2}


def test_a_lost_checkpoint_is_recomputed(
    app: FastAPI, engine: Engine, pdf_bytes: bytes, tmp_path: Path
) -> None:
    created = upload(TestClient(app), pdf_bytes)
    counting = Counting(app)
    counting.crash_in = "embed"
    worker = app.state.container.worker
    with pytest.raises(Crash):
        worker.run_once()

    storage = app.state.container.storage
    job_id = next(iter((tmp_path / "uploads" / "jobs").iterdir())).name
    storage.delete(f"jobs/{job_id}/1/extract.json")  # written by attempt 1

    requeue_crashed(app, engine)
    worker.run_once()
    assert status(app, created["id"]) == "ready"
    assert counting.calls["extract"] == 2  # its checkpoint was gone
    assert counting.calls["chunk"] == 1


def test_checkpoints_are_deleted_once_the_job_is_done(
    app: FastAPI, engine: Engine, pdf_bytes: bytes, tmp_path: Path
) -> None:
    upload(TestClient(app), pdf_bytes)
    app.state.container.worker.run_once()

    assert steps(engine) == {"extract": ("done", 1), "chunk": ("done", 1), "embed": ("done", 1)}
    jobs = tmp_path / "uploads" / "jobs"
    assert not jobs.exists() or not any(jobs.iterdir())


def test_a_ready_document_emits_one_event_in_the_same_transaction(
    app: FastAPI, engine: Engine, pdf_bytes: bytes
) -> None:
    created = upload(TestClient(app), pdf_bytes)
    app.state.container.worker.run_once()

    with engine.connect() as conn:
        events = conn.execute(
            text("SELECT kind, aggregate_type, aggregate_id, payload FROM outbox")
        ).all()
    assert len(events) == 1
    kind, aggregate_type, aggregate_id, payload = events[0]
    assert (kind, aggregate_type, aggregate_id) == ("document_ready", "document", created["id"])
    assert payload["chunks"] > 0
    uuid.UUID(aggregate_id)
