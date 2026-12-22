"""PR 2 hardening, end to end: the database and the file store stay in step through outages,
refusals, repeats and crashes, and nobody reaches another person's files."""

import io
import os
import time
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.cli import run as cli
from app.core.errors import StorageUnavailable
from app.services.storage_cleanup import StorageCleanup, StorageReconciler
from app.workflow.events import DOCUMENT_DELETED, Event
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import make_pdf

RULE = "Rule {n}. Pension is admissible after ten years of qualifying service. " * 3


def pdf(path: Path, seed: str = "") -> bytes:
    return make_pdf([[seed + RULE.format(n=1)], [RULE.format(n=2)]], path).read_bytes()


def outage(operation: str = "delete") -> StorageUnavailable:
    return StorageUnavailable(operation=operation, reason="EndpointConnectionError")


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, outbox, outbox_consumed CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> FastAPI:
    return build_app(tmp_path)


def files(app: FastAPI) -> list[Path]:
    return sorted(Path(app.state.settings.upload_dir).rglob("*.pdf"))


def rows(engine: Engine, sql: str) -> list[tuple[object, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql))]


# --- deletion --------------------------------------------------------------------------------


def test_a_delete_during_an_outage_removes_the_file_once_the_store_is_back(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    storage = app.state.container.storage
    real_delete = storage.delete
    down = {"on": True}

    def flaky(key: str) -> None:
        if down["on"]:
            raise outage()
        real_delete(key)

    monkeypatch.setattr(storage, "delete", flaky)

    assert client.delete(f"{API}/documents/{created['id']}").status_code == 204
    assert rows(engine, "SELECT id FROM documents") == []
    assert len(files(app)) == 1  # the store was down
    assert rows(engine, "SELECT kind, delivered_at IS NULL FROM outbox") == [
        (DOCUMENT_DELETED, True)
    ]

    worker = app.state.container.worker
    assert worker.deliver_once() == 1  # still down: retried later, with backoff
    assert rows(engine, "SELECT attempts, delivered_at IS NULL, dead_at IS NULL FROM outbox") == [
        (1, True, True)
    ]
    assert "EndpointConnectionError" in str(rows(engine, "SELECT last_error FROM outbox")[0][0])

    down["on"] = False
    with engine.begin() as conn:
        conn.execute(text("UPDATE outbox SET available_at = now()"))
    assert worker.deliver_once() == 1
    assert files(app) == []
    assert rows(engine, "SELECT delivered_at IS NOT NULL FROM outbox") == [(True,)]


def test_a_delete_removes_the_file_at_once_when_the_store_answers(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    assert client.delete(f"{API}/documents/{created['id']}").status_code == 204
    assert files(app) == []
    assert app.state.container.worker.deliver_once() == 1  # the consumer's repeat is harmless
    assert rows(engine, "SELECT delivered_at IS NOT NULL, last_error FROM outbox") == [(True, None)]


def test_deleting_twice_is_harmless(app: FastAPI, engine: Engine, tmp_path: Path) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    assert client.delete(f"{API}/documents/{created['id']}").status_code == 204
    second = client.delete(f"{API}/documents/{created['id']}")
    assert second.status_code == 404  # already gone; nothing changes and no second event
    assert len(rows(engine, "SELECT event_id FROM outbox")) == 1


def test_the_cleanup_consumer_can_run_any_number_of_times(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    key = files(app)[0].relative_to(app.state.settings.upload_dir).as_posix()
    cleanup = StorageCleanup(app.state.container.storage)
    event = Event(
        event_id=uuid.uuid4(),
        kind=DOCUMENT_DELETED,
        aggregate_type="document",
        aggregate_id=created["id"],
        aggregate_seq=0,
        payload={"storage_key": key},
    )
    with app.state.session_factory() as session:
        for _ in range(3):
            cleanup.handle(session, event)
    assert files(app) == []


def test_a_dead_lettered_cleanup_can_be_requeued(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    storage = app.state.container.storage
    real_delete = storage.delete
    monkeypatch.setattr(storage, "delete", lambda key: (_ for _ in ()).throw(outage()))
    client.delete(f"{API}/documents/{created['id']}")
    with engine.begin() as conn:
        conn.execute(text("UPDATE outbox SET attempts = 7"))  # one short of OUTBOX_MAX_ATTEMPTS
    app.state.container.worker.deliver_once()
    assert rows(engine, "SELECT dead_at IS NOT NULL FROM outbox") == [(True,)]

    monkeypatch.setattr(storage, "delete", real_delete)
    with app.state.session_factory() as session:
        assert cli(["outbox", "requeue", "--all"], session, io.StringIO()) == 0
    app.state.container.worker.deliver_once()
    assert files(app) == []


# --- isolation -------------------------------------------------------------------------------


def test_another_person_cannot_reach_or_remove_the_file(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    client = TestClient(app)
    created = upload(client, pdf(tmp_path / "a.pdf"))
    app.state.container.worker.run_once()
    document = f"{API}/documents/{created['id']}"

    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    assert client.get(document).status_code == 404
    assert client.get(f"{document}/topics").status_code == 404
    assert client.post(f"{document}/search", json={"query": "pension"}).status_code == 404
    assert client.delete(document).status_code == 404
    app.dependency_overrides.clear()

    assert len(files(app)) == 1
    assert rows(engine, "SELECT event_id FROM outbox WHERE kind = 'document_deleted'") == []
    assert client.get(document).json()["status"] == "ready"


def test_no_route_takes_a_storage_key_or_returns_one(app: FastAPI, tmp_path: Path) -> None:
    created = upload(TestClient(app), pdf(tmp_path / "a.pdf"))
    assert "storage_key" not in created
    for route in app.routes:
        for param in getattr(route, "param_convertors", {}):
            assert "key" not in param.lower() or param == "idempotency_key", route


# --- uploads ---------------------------------------------------------------------------------


def test_an_upload_the_store_refuses_leaves_no_records(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_: object) -> str:
        raise StorageUnavailable(operation="upload", reason="AccessDenied")

    monkeypatch.setattr(app.state.container.storage, "save", refuse)
    response = TestClient(app).post(
        f"{API}/documents", files={"file": ("a.pdf", pdf(tmp_path / "a.pdf"), "application/pdf")}
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "STORAGE_UNAVAILABLE"
    assert "AccessDenied" not in response.text  # the reason is logged, not shown
    assert (
        rows(engine, "SELECT id FROM documents") == [] and rows(engine, "SELECT id FROM jobs") == []
    )


def test_a_failed_transaction_after_storing_removes_the_file(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.repositories.jobs import PostgresJobQueue

    def broken(self: object, **_: object) -> str:
        raise RuntimeError("database went away")

    monkeypatch.setattr(PostgresJobQueue, "enqueue", broken)
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        f"{API}/documents", files={"file": ("a.pdf", pdf(tmp_path / "a.pdf"), "application/pdf")}
    )
    assert response.status_code == 500
    assert rows(engine, "SELECT id FROM documents") == []
    assert files(app) == []


# --- processing --------------------------------------------------------------------------------


def test_a_store_outage_during_processing_is_retried(
    app: FastAPI, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = upload(TestClient(app), pdf(tmp_path / "a.pdf"))
    storage = app.state.container.storage
    real_open = storage.open_local
    down = {"on": True}

    def flaky(key: str):  # type: ignore[no-untyped-def]
        if down["on"]:
            raise outage("download")
        return real_open(key)

    monkeypatch.setattr(storage, "open_local", flaky)
    worker = app.state.container.worker
    assert worker.run_once() is True
    assert rows(engine, "SELECT status, last_error FROM jobs")[0][0] == "queued"
    down["on"] = False
    assert worker.run_once() is True
    assert TestClient(app).get(f"{API}/documents/{created['id']}").json()["status"] == "ready"


def test_a_missing_file_fails_the_document_with_a_clear_message(
    app: FastAPI, tmp_path: Path
) -> None:
    created = upload(TestClient(app), pdf(tmp_path / "a.pdf"))
    for path in files(app):
        path.unlink()
    app.state.container.worker.run_once()
    view = TestClient(app).get(f"{API}/documents/{created['id']}").json()
    assert view["status"] == "failed" and "no longer stored" in view["error"]


# --- reconciliation ------------------------------------------------------------------------------


def age(path: Path, hours: float) -> None:
    then = time.time() - hours * 3600
    os.utime(path, (then, then))


def reconciler(app: FastAPI, grace_hours: float = 6) -> StorageReconciler:
    return StorageReconciler(
        session_factory=app.state.session_factory,
        storage=app.state.container.storage,
        grace_hours=grace_hours,
    )


def test_the_sweep_removes_only_old_unreferenced_files_of_our_own_shape(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    client = TestClient(app)
    kept = upload(client, pdf(tmp_path / "a.pdf", "A"))
    for path in files(app):
        age(path, 48)  # the referenced document is old too, and must stay
    storage = app.state.container.storage
    base = Path(app.state.settings.upload_dir)
    orphan = "0123456789abcdef/" + str(uuid.uuid4()) + ".pdf"
    recent = "0123456789abcdef/" + str(uuid.uuid4()) + ".pdf"
    stale_job = f"jobs/{uuid.uuid4()}/extract.json"
    storage.write_bytes(orphan, b"%PDF-1.7")
    storage.write_bytes(recent, b"%PDF-1.7")
    storage.write_bytes(stale_job, b"[]")
    storage.write_bytes("notes/readme.txt", b"someone else's")
    for key in (orphan, stale_job, "notes/readme.txt"):
        age(base / key, 48)

    report = reconciler(app).run(delete=True)

    assert sorted(report.orphans) == sorted([orphan, stale_job])
    assert (report.deleted, report.recent, report.unknown) == (2, 1, 1)
    assert not (base / orphan).exists() and not (base / stale_job).exists()
    assert (base / recent).exists() and (base / "notes/readme.txt").exists()
    assert client.get(f"{API}/documents/{kept['id']}").status_code == 200
    assert len(files(app)) == 2  # the kept document and the recent one


def test_checkpoints_of_an_unfinished_job_are_kept(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    upload(TestClient(app), pdf(tmp_path / "a.pdf"))
    job_id = rows(engine, "SELECT id FROM jobs")[0][0]
    storage = app.state.container.storage
    storage.write_bytes(f"jobs/{job_id}/extract.json", b"[]")
    age(Path(app.state.settings.upload_dir) / f"jobs/{job_id}/extract.json", 48)
    assert reconciler(app).run(delete=True).orphans == []


def test_the_sweep_refuses_when_most_files_look_orphaned(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    """An empty or wrong database would make every file look orphaned."""
    storage = app.state.container.storage
    base = Path(app.state.settings.upload_dir)
    for _ in range(12):
        key = "0123456789abcdef/" + str(uuid.uuid4()) + ".pdf"
        storage.write_bytes(key, b"%PDF-1.7")
        age(base / key, 48)
    report = reconciler(app).run(delete=True)
    assert report.refused and report.deleted == 0 and len(files(app)) == 12
    assert reconciler(app).run(delete=True, force=True).deleted == 12


def test_the_cli_lists_orphans_without_deleting_by_default(
    app: FastAPI, engine: Engine, tmp_path: Path
) -> None:
    storage = app.state.container.storage
    key = "0123456789abcdef/" + str(uuid.uuid4()) + ".pdf"
    storage.write_bytes(key, b"%PDF-1.7")
    age(Path(app.state.settings.upload_dir) / key, 48)
    out = io.StringIO()
    with app.state.session_factory() as session:
        assert cli(["storage", "orphans"], session, out, storage=storage) == 0
        assert key in out.getvalue() and "deleted 0" in out.getvalue()
        assert cli(["storage", "orphans", "--delete"], session, io.StringIO(), storage=storage) == 0
    assert files(app) == []


def test_the_worker_sweeps_on_its_schedule_not_at_startup(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = app.state.container.worker
    calls: list[bool] = []
    monkeypatch.setattr(worker._reconciler, "run", lambda *, delete: calls.append(delete))
    worker._reconcile_seconds = 0.01
    worker.housekeeping()
    assert calls == []  # first housekeeping only starts the clock
    time.sleep(0.02)
    worker.housekeeping()
    assert calls == [True]
