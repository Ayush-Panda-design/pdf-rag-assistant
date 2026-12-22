"""PR 2: large uploads. Per-person limits (administrators upload the rulebooks), a cheap check
at upload instead of extracting every page in the request, backpressure when the queue is full,
the object-store path end to end, and the real Education Manual when it is available."""

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.errors import EncryptedPdf, NoExtractableText, TooManyPages
from app.rag.pdf_loader import PyMuPdfLoader
from app.services.storage_cleanup import StorageReconciler
from tests.gcs_server import gcs_endpoint
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import make_encrypted_pdf, make_image_only_pdf, make_pdf
from tests.s3_server import S3Endpoint, s3_server

DEMO_EMAIL = "demo@localhost"  # the fixed person tests act as (AUTH_MODE=demo)
RULE = "Rule {n}. A teacher appointed against a sanctioned post is entitled to pension. " * 3


def rulebook(path: Path, pages: int) -> bytes:
    return make_pdf([[RULE.format(n=n)] for n in range(1, pages + 1)], path).read_bytes()


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


def documents(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM documents")).scalar_one())


# --- limits per person --------------------------------------------------------------------


def test_a_person_is_held_to_their_page_limit(engine: Engine, tmp_path: Path) -> None:
    app = build_app(tmp_path, max_pdf_pages=3, admin_max_pdf_pages=50)
    result = upload(TestClient(app), rulebook(tmp_path / "r.pdf", 5))
    assert result["status_code"] == 422 and result["error"]["code"] == "TOO_MANY_PAGES"
    assert documents(engine) == 0


def test_an_administrator_uploads_past_the_ordinary_limits(engine: Engine, tmp_path: Path) -> None:
    app = build_app(
        tmp_path,
        admin_emails=DEMO_EMAIL,
        max_pdf_pages=3,
        admin_max_pdf_pages=50,
        max_upload_mb=1,
        admin_max_upload_mb=5,
    )
    content = rulebook(tmp_path / "r.pdf", 5) + b"\n%" + b"0" * (2 * 1024 * 1024)  # ~2 MB
    result = upload(TestClient(app), content)
    assert result["status_code"] == 202, result
    assert result["page_count"] == 5
    app.state.container.worker.run_once()
    assert TestClient(app).get(f"{API}/documents/{result['id']}").json()["status"] == "ready"


def test_the_signed_in_person_is_told_their_own_limits(tmp_path: Path, engine: Engine) -> None:
    ordinary = build_app(tmp_path, max_upload_mb=20, admin_max_upload_mb=200)
    admin = build_app(tmp_path, admin_emails=DEMO_EMAIL, max_upload_mb=20, admin_max_upload_mb=200)
    assert TestClient(ordinary).get(f"{API}/auth/me").json()["max_upload_mb"] == 20
    assert TestClient(admin).get(f"{API}/auth/me").json()["max_upload_mb"] == 200


def test_a_100_mb_upload_is_accepted_on_the_admin_path(engine: Engine, tmp_path: Path) -> None:
    """The design's large-file fixture: a text PDF padded with a 100 MB attachment."""
    path = tmp_path / "big.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Odisha Education Code, Rule 1. " * 10)
    document.embfile_add("annexure.bin", os.urandom(100 * 1024 * 1024))
    document.save(path)
    document.close()
    assert path.stat().st_size > 100 * 1024 * 1024

    app = build_app(tmp_path, admin_emails=DEMO_EMAIL)  # default admin limit: 200 MB
    with path.open("rb") as stream:
        response = TestClient(app).post(
            f"{API}/documents", files={"file": ("big.pdf", stream, "application/pdf")}
        )
    assert response.status_code == 202, response.text
    stored = Path(app.state.settings.upload_dir).rglob("*.pdf")
    assert [p.stat().st_size for p in stored] == [path.stat().st_size]


# --- the cheap check at upload --------------------------------------------------------------


def loader() -> PyMuPdfLoader:
    return PyMuPdfLoader(max_pages=1000, min_extracted_chars=100)


def test_inspect_counts_pages_without_extracting_them_all(tmp_path: Path) -> None:
    path = make_pdf([[RULE.format(n=n)] for n in range(200)], tmp_path / "r.pdf")
    assert loader().inspect(path, max_pages=500) == 200


def test_inspect_uses_the_lower_of_the_two_page_limits(tmp_path: Path) -> None:
    path = make_pdf([[RULE.format(n=n)] for n in range(20)], tmp_path / "r.pdf")
    with pytest.raises(TooManyPages):
        loader().inspect(path, max_pages=10)
    with pytest.raises(TooManyPages):
        PyMuPdfLoader(max_pages=10, min_extracted_chars=100).inspect(path, max_pages=500)


def test_inspect_finds_text_that_only_late_pages_have(tmp_path: Path) -> None:
    """The sample may miss it; the full check then runs before the file is refused."""
    pages: list[list[str]] = [[] for _ in range(99)] + [[RULE.format(n=1)]]
    assert loader().inspect(make_pdf(pages, tmp_path / "late.pdf"), max_pages=500) == 100


def test_inspect_refuses_what_load_refuses(tmp_path: Path) -> None:
    with pytest.raises(EncryptedPdf):
        loader().inspect(make_encrypted_pdf(tmp_path / "e.pdf"), max_pages=10)
    with pytest.raises(NoExtractableText):
        loader().inspect(make_image_only_pdf(tmp_path / "i.pdf"), max_pages=10)


# --- backpressure ---------------------------------------------------------------------------


def test_uploads_report_how_many_documents_are_ahead(engine: Engine, tmp_path: Path) -> None:
    client = TestClient(build_app(tmp_path))
    first = upload(client, rulebook(tmp_path / "a.pdf", 1))
    second = upload(client, rulebook(tmp_path / "b.pdf", 2))
    assert (first["queued_ahead"], second["queued_ahead"]) == (0, 1)


def test_a_full_queue_refuses_with_a_retry_time_and_stores_nothing(
    engine: Engine, tmp_path: Path
) -> None:
    app = build_app(tmp_path, job_queue_max=1)
    client = TestClient(app)
    assert upload(client, rulebook(tmp_path / "a.pdf", 1))["status_code"] == 202

    response = client.post(
        f"{API}/documents",
        files={"file": ("b.pdf", rulebook(tmp_path / "b.pdf", 2), "application/pdf")},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "QUEUE_FULL"
    assert int(response.headers["Retry-After"]) > 0
    assert documents(engine) == 1
    assert len(list(Path(app.state.settings.upload_dir).rglob("*.pdf"))) == 1

    app.state.container.worker.run_once()  # the queue drains, so the retry is accepted
    assert upload(client, rulebook(tmp_path / "b.pdf", 2))["status_code"] == 202


def test_a_repeat_of_a_stored_file_is_answered_even_when_the_queue_is_full(
    engine: Engine, tmp_path: Path
) -> None:
    client = TestClient(build_app(tmp_path, job_queue_max=1))
    content = rulebook(tmp_path / "a.pdf", 1)
    upload(client, content)
    again = upload(client, content)
    assert again["status_code"] == 202 and again["duplicate"] is True


# --- object storage end to end --------------------------------------------------------------


@pytest.fixture(scope="module")
def s3() -> Iterator[S3Endpoint]:
    with s3_server() as endpoint:
        yield endpoint


def test_a_document_is_processed_from_an_object_store(
    engine: Engine, tmp_path: Path, s3: S3Endpoint
) -> None:
    bucket = s3.new_bucket()
    app = build_app(
        tmp_path,
        storage_backend="s3",
        s3_bucket=bucket,
        s3_endpoint_url=s3.url,
        s3_region=s3.region,
        s3_access_key_id=s3.access_key_id,
        s3_secret_access_key=s3.secret_access_key,
    )
    created = upload(TestClient(app), rulebook(tmp_path / "r.pdf", 3))
    assert created["status_code"] == 202
    objects = [o["Key"] for o in s3.client().list_objects_v2(Bucket=bucket)["Contents"]]
    assert len(objects) == 1 and objects[0].endswith(f"/{created['id']}.pdf")
    assert not list(Path(app.state.settings.upload_dir).rglob("*"))  # nothing on local disk

    assert app.state.container.worker.run_once() is True
    view = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert view["status"] == "ready"
    left = [o["Key"] for o in s3.client().list_objects_v2(Bucket=bucket)["Contents"]]
    assert left == objects  # the job's checkpoints were removed; the PDF stays


def test_deleting_a_document_removes_its_object(
    engine: Engine, tmp_path: Path, s3: S3Endpoint
) -> None:
    bucket = s3.new_bucket()
    app = build_app(
        tmp_path,
        storage_backend="s3",
        s3_bucket=bucket,
        s3_endpoint_url=s3.url,
        s3_region=s3.region,
        s3_access_key_id=s3.access_key_id,
        s3_secret_access_key=s3.secret_access_key,
    )
    created = upload(TestClient(app), rulebook(tmp_path / "r.pdf", 1))
    assert TestClient(app).delete(f"{API}/documents/{created['id']}").status_code == 204
    assert s3.client().list_objects_v2(Bucket=bucket).get("KeyCount", 0) == 0


def test_a_document_goes_through_google_cloud_storage(engine: Engine, tmp_path: Path) -> None:
    """Upload, process, delete and sweep with GCS as the store (the emulator)."""
    gcs = gcs_endpoint()
    bucket = gcs.new_bucket()
    app = build_app(
        tmp_path,
        storage_backend="gcs",
        gcs_bucket=bucket,
        gcs_endpoint_url=gcs.url,
        gcs_anonymous=True,
    )

    def names() -> list[str]:
        return sorted(b.name for b in gcs.client().list_blobs(bucket))

    created = upload(TestClient(app), rulebook(tmp_path / "r.pdf", 3))
    assert created["status_code"] == 202
    objects = names()
    assert len(objects) == 1 and objects[0].endswith(f"/{created['id']}.pdf")
    assert not list(Path(app.state.settings.upload_dir).rglob("*"))  # nothing on local disk

    assert app.state.container.worker.run_once() is True
    assert TestClient(app).get(f"{API}/documents/{created['id']}").json()["status"] == "ready"
    assert names() == objects  # the job's checkpoints were removed; the PDF stays

    report = StorageReconciler(
        session_factory=app.state.session_factory,
        storage=app.state.container.storage,
        grace_hours=0,
    ).run(delete=True)
    assert report.orphans == [] and names() == objects

    assert TestClient(app).delete(f"{API}/documents/{created['id']}").status_code == 204
    assert names() == []


# --- the real manual --------------------------------------------------------------------------

MANUAL = os.environ.get("EDUCATION_MANUAL_PDF")


@pytest.mark.skipif(not MANUAL, reason="set EDUCATION_MANUAL_PDF to the Education Manual's path")
def test_the_education_manual_uploads_and_survives_a_worker_restart(
    engine: Engine, tmp_path: Path
) -> None:
    """PR 2's pass condition: 94 MB and 555 pages through the admin path, and a crash mid-way
    resumes from the finished extraction instead of starting over."""
    from tests.test_job_steps import Counting, Crash, requeue_crashed

    path = Path(str(MANUAL))
    assert path.stat().st_size > 90 * 1024 * 1024
    app = build_app(tmp_path, admin_emails=DEMO_EMAIL)
    started = time.monotonic()
    with path.open("rb") as stream:
        response = TestClient(app).post(
            f"{API}/documents", files={"file": (path.name, stream, "application/pdf")}
        )
    upload_seconds = time.monotonic() - started
    assert response.status_code == 202, response.text
    created = response.json()
    assert created["page_count"] == 555
    assert upload_seconds < 60, f"upload took {upload_seconds:.0f} s"

    counting = Counting(app)
    counting.crash_in = "embed"  # the worker dies after extraction and chunking finished
    worker = app.state.container.worker
    with pytest.raises(Crash):
        worker.run_once()
    requeue_crashed(app, engine)
    assert worker.run_once() is True

    view = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert view["status"] == "ready", view
    assert counting.calls["extract"] == 1  # not repeated after the restart
    with engine.connect() as conn:
        chunks = conn.execute(text("SELECT count(*) FROM chunks")).scalar_one()
    assert chunks > 500
