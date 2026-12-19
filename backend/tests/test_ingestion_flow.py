"""End-to-end ingestion against real Postgres: upload -> job -> chunks -> ready."""

import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_owner
from app.core.errors import ProviderBusy
from app.main import create_app
from app.rag.fake_embedder import FakeEmbedder
from app.repositories.chunks import ChunkRepository
from tests.conftest import DIM, TEST_DB_URL, make_settings
from tests.pdf_fixtures import (
    LEAVE_POLICY,
    make_blank_pdf,
    make_encrypted_pdf,
    make_image_only_pdf,
    make_pdf,
)

API = "/api/v1"
OWNER = "demo-owner"


class FlakyEmbedder(FakeEmbedder):
    """Fails with a transient error for the first `failures` calls."""

    def __init__(self, failures: int) -> None:
        super().__init__(dimension=DIM)
        self.failures = failures

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.failures > 0:
            self.failures -= 1
            raise ProviderBusy()
        return super().embed_documents(texts)


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


def build_app(
    tmp_path: Path, *, embedder: FakeEmbedder | None = None, **overrides: object
) -> FastAPI:
    settings = make_settings(
        database_url=TEST_DB_URL,
        embedding_dim=DIM,
        upload_dir=str(tmp_path / "uploads"),
        **overrides,
    )
    return create_app(settings, embedder=embedder or FakeEmbedder(dimension=DIM))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(tmp_path)


@pytest.fixture
def pdf_bytes(tmp_path: Path) -> bytes:
    return make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()


def upload(client: TestClient, content: bytes, name: str = "policy.pdf") -> dict:  # type: ignore[type-arg]
    response = client.post(f"{API}/documents", files={"file": (name, content, "application/pdf")})
    return {"status_code": response.status_code, **response.json()}


def test_upload_then_worker_makes_document_ready_with_chunks_and_timings(
    app: FastAPI, session: Session, pdf_bytes: bytes
) -> None:
    client = TestClient(app)
    created = upload(client, pdf_bytes)
    assert created["status_code"] == 202
    assert created["status"] == "processing" and created["duplicate"] is False

    assert app.state.container.worker.run_once() is True
    assert app.state.container.worker.run_once() is False  # nothing left

    document = client.get(f"{API}/documents/{created['id']}").json()
    assert document["status"] == "ready" and document["page_count"] == 3
    chunk_count = ChunkRepository(session).count(
        owner_id=OWNER, document_id=uuid.UUID(created["id"])
    )
    assert chunk_count >= 2
    timings = session.scalar(text("SELECT timings FROM jobs LIMIT 1"))
    assert set(timings) == {"extraction", "chunking", "embedding", "db_insert"}


def test_reuploading_the_same_file_returns_the_existing_document(
    app: FastAPI, pdf_bytes: bytes, session: Session
) -> None:
    client = TestClient(app)
    first = upload(client, pdf_bytes)
    second = upload(client, pdf_bytes, name="renamed.pdf")
    assert second["duplicate"] is True and second["id"] == first["id"]
    assert session.scalar(text("SELECT count(*) FROM jobs")) == 1


def test_other_owner_cannot_see_the_document(app: FastAPI, pdf_bytes: bytes) -> None:
    client = TestClient(app)
    created = upload(client, pdf_bytes)

    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    response = client.get(f"{API}/documents/{created['id']}")
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"
    assert client.get(f"{API}/documents").json() == []


@pytest.mark.parametrize(
    ("builder", "status", "code"),
    [
        (lambda p: b"just plain text, definitely not a pdf" * 20, 422, "INVALID_PDF"),
        (lambda p: b"", 422, "INVALID_PDF"),
        (lambda p: make_encrypted_pdf(p).read_bytes(), 422, "ENCRYPTED_PDF"),
        (lambda p: make_image_only_pdf(p).read_bytes(), 422, "NO_EXTRACTABLE_TEXT"),
        (lambda p: make_blank_pdf(p).read_bytes(), 422, "NO_EXTRACTABLE_TEXT"),
    ],
    ids=["not-a-pdf", "empty", "encrypted", "image-only", "blank"],
)
def test_bad_uploads_are_rejected_with_stable_codes(
    app: FastAPI,
    tmp_path: Path,
    builder,
    status: int,
    code: str,  # type: ignore[no-untyped-def]
) -> None:
    response = TestClient(app).post(
        f"{API}/documents",
        files={"file": ("x.pdf", builder(tmp_path / "f.pdf"), "application/pdf")},
    )
    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_oversized_upload_is_rejected(engine: Engine, tmp_path: Path) -> None:
    client = TestClient(build_app(tmp_path, max_upload_mb=1))
    big = b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 10)
    response = client.post(f"{API}/documents", files={"file": ("big.pdf", big, "application/pdf")})
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_pdf_with_too_many_pages_is_rejected(engine: Engine, tmp_path: Path) -> None:
    client = TestClient(build_app(tmp_path, max_pdf_pages=2))
    content = make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes()
    response = client.post(
        f"{API}/documents", files={"file": ("p.pdf", content, "application/pdf")}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "TOO_MANY_PAGES"


def test_job_left_running_by_a_killed_worker_is_recovered_and_finishes(
    app: FastAPI, session: Session, pdf_bytes: bytes, engine: Engine
) -> None:
    client = TestClient(app)
    created = upload(client, pdf_bytes)
    worker = app.state.container.worker

    # Simulate a crash mid-job: the job was claimed (running) but the process died.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE jobs SET status='running', attempts=1, locked_at = now() - interval '1 hour'"
            )
        )
    assert worker.run_once() is False  # a running job is not claimable

    assert worker.recover() == 1
    assert worker.run_once() is True
    assert client.get(f"{API}/documents/{created['id']}").json()["status"] == "ready"


def test_rerunning_a_job_does_not_duplicate_chunks(
    app: FastAPI, session: Session, pdf_bytes: bytes, engine: Engine
) -> None:
    client = TestClient(app)
    created = upload(client, pdf_bytes)
    worker = app.state.container.worker
    worker.run_once()
    before = ChunkRepository(session).count(owner_id=OWNER, document_id=uuid.UUID(created["id"]))

    with engine.begin() as conn:
        conn.execute(text("UPDATE jobs SET status='queued'"))
    worker.run_once()
    session.expire_all()
    after = ChunkRepository(session).count(owner_id=OWNER, document_id=uuid.UUID(created["id"]))
    assert before == after > 0


def test_transient_provider_error_retries_then_succeeds(
    engine: Engine, tmp_path: Path, pdf_bytes: bytes
) -> None:
    app = build_app(tmp_path, embedder=FlakyEmbedder(failures=1), job_max_attempts=3)
    client = TestClient(app)
    created = upload(client, pdf_bytes)
    worker = app.state.container.worker

    worker.run_once()  # fails with a transient error, goes back to the queue
    assert client.get(f"{API}/documents/{created['id']}").json()["status"] == "processing"
    worker.run_once()  # succeeds
    assert client.get(f"{API}/documents/{created['id']}").json()["status"] == "ready"


def test_exhausted_retries_fail_the_document_and_reupload_retries_it(
    engine: Engine, tmp_path: Path, pdf_bytes: bytes
) -> None:
    flaky = FlakyEmbedder(failures=99)
    app = build_app(tmp_path, embedder=flaky, job_max_attempts=2)
    client = TestClient(app)
    created = upload(client, pdf_bytes)
    worker = app.state.container.worker

    worker.run_once()
    worker.run_once()
    failed = client.get(f"{API}/documents/{created['id']}").json()
    assert failed["status"] == "failed" and "busy" in failed["error"].lower()

    flaky.failures = 0  # the provider recovers
    again = upload(client, pdf_bytes)
    assert again["duplicate"] is False and again["id"] == created["id"]
    worker.run_once()
    assert client.get(f"{API}/documents/{created['id']}").json()["status"] == "ready"
