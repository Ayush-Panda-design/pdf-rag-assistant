"""Deleting a document removes it, its chunks, its chats and its file, and frees the PDF."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.prompt import QAModelOutput
from tests.helpers import API, build_app, chat, count, fake_llm, qa_output, ready_document, upload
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
        conn.execute(text("TRUNCATE documents CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(tmp_path, llm=fake_llm(_answer))


def test_delete_removes_document_chunks_chats_and_file(
    app: FastAPI, tmp_path: Path, engine: Engine
) -> None:
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)
    assert chat(client, document_id).status_code == 200
    stored = list((tmp_path / "uploads").rglob("*.pdf"))
    assert len(stored) == 1

    response = client.delete(f"{API}/documents/{document_id}")

    assert response.status_code == 204 and response.content == b""
    assert client.get(f"{API}/documents").json() == []
    assert client.get(f"{API}/documents/{document_id}").status_code == 404
    for table in ("documents", "chunks", "jobs", "conversations", "messages"):
        assert count(engine, table) == 0, table
    assert list((tmp_path / "uploads").rglob("*.pdf")) == []


def test_the_same_file_can_be_uploaded_again_after_deleting(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    content = make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()
    first = upload(client, content)
    app.state.container.worker.run_once()

    assert client.delete(f"{API}/documents/{first['id']}").status_code == 204
    second = upload(client, content)

    assert second["duplicate"] is False and second["id"] != first["id"]
    app.state.container.worker.run_once()
    assert client.get(f"{API}/documents/{second['id']}").json()["status"] == "ready"


def test_deleting_an_unknown_document_is_not_found(app: FastAPI) -> None:
    response = TestClient(app).delete(f"{API}/documents/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


def test_another_owner_cannot_delete_it(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    assert client.delete(f"{API}/documents/{document_id}").status_code == 404

    app.dependency_overrides.clear()
    assert client.get(f"{API}/documents/{document_id}").status_code == 200


def test_a_document_still_being_processed_can_be_deleted(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    content = make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()
    created = upload(client, content)  # queued, not processed yet

    assert client.delete(f"{API}/documents/{created['id']}").status_code == 204
    assert app.state.container.worker.run_once() is False  # its job went with it


def test_a_leftover_file_does_not_make_the_delete_fail(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    def broken_delete(key: str) -> None:
        raise PermissionError("file is in use")

    monkeypatch.setattr(app.state.container.storage, "delete", broken_delete)

    assert client.delete(f"{API}/documents/{document_id}").status_code == 204
    assert client.get(f"{API}/documents/{document_id}").status_code == 404
