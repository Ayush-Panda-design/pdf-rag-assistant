"""A document offers starter questions built from its own section headings."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.prompt import QAModelOutput
from tests.helpers import API, build_app, fake_llm, qa_output, ready_document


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


def test_topics_come_from_the_documents_own_headings(app: FastAPI, tmp_path: Path) -> None:
    document_id = ready_document(app, tmp_path)

    response = TestClient(app).get(f"{API}/documents/{document_id}/topics")

    assert response.status_code == 200
    assert response.json() == {"topics": ["Annual Leave", "Sick Leave", "Parental Leave"]}


def test_a_document_still_being_processed_has_no_topics_yet(app: FastAPI, tmp_path: Path) -> None:
    from tests.helpers import upload
    from tests.pdf_fixtures import LEAVE_POLICY, make_pdf

    client = TestClient(app)
    created = upload(client, make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())

    assert client.get(f"{API}/documents/{created['id']}/topics").json() == {"topics": []}


def test_unknown_document_is_not_found(app: FastAPI) -> None:
    response = TestClient(app).get(f"{API}/documents/00000000-0000-0000-0000-000000000000/topics")
    assert response.status_code == 404


def test_another_owner_cannot_read_the_topics(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    document_id = ready_document(app, tmp_path)

    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    assert client.get(f"{API}/documents/{document_id}/topics").status_code == 404
    app.dependency_overrides.clear()
