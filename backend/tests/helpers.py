"""Shared helpers for tests that run the whole app against the Postgres test database."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.llm.base import LLMClient, LLMMessage
from app.llm.fake import FakeLLM
from app.main import create_app
from app.prompt import (
    BOOK_SEARCH_SYSTEM_PROMPT,
    BOOK_SKIM_SYSTEM_PROMPT,
    INTENT_SYSTEM_PROMPT,
    LETTER_SYSTEM_PROMPT,
    QA_SYSTEM_PROMPT,
    AnswerClaim,
    BookSearch,
    BookSkim,
    IntentOutput,
    QAModelOutput,
)
from app.rag.fake_embedder import FakeEmbedder
from app.rag.library import LibraryBook
from app.services.auth import GoogleVerifier
from tests.conftest import DIM, TEST_DB_URL, make_settings
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf

API = "/api/v1"
OWNER = "demo-owner"


def build_app(
    tmp_path: Path,
    *,
    embedder: FakeEmbedder | None = None,
    llm: LLMClient | None = None,
    google: GoogleVerifier | None = None,
    books: Sequence[LibraryBook] = (),
    **overrides: object,
) -> FastAPI:
    settings = make_settings(
        database_url=TEST_DB_URL,
        embedding_dim=DIM,
        upload_dir=str(tmp_path / "uploads"),
        **overrides,
    )
    return create_app(
        settings,
        embedder=embedder or FakeEmbedder(dimension=DIM),
        llm=llm,
        google=google,
        books=books,
    )


def upload(client: TestClient, content: bytes, name: str = "policy.pdf") -> dict[str, Any]:
    response = client.post(f"{API}/documents", files={"file": (name, content, "application/pdf")})
    return {"status_code": response.status_code, **response.json()}


# --- fake model routing -----------------------------------------------------------------------

Handler = Callable[[Sequence[LLMMessage]], BaseModel]


def system_of(messages: Sequence[LLMMessage]) -> str:
    return next(m.content for m in messages if m.role == "system")


def fake_llm(
    qa: Handler | None = None,
    *,
    letter: Handler | None = None,
    intent: str | Callable[[Sequence[LLMMessage]], str] = "question",
    standalone: Callable[[str], str] | None = None,
) -> FakeLLM:
    """A fake model that answers each kind of call (intent, QA, letter) with its own handler."""

    def handler(messages: Sequence[LLMMessage]) -> BaseModel:
        system = system_of(messages)
        if system.startswith(INTENT_SYSTEM_PROMPT):
            latest = _latest_message(messages)
            return IntentOutput(
                intent=intent(messages) if callable(intent) else intent,  # type: ignore[arg-type]
                standalone_question=standalone(latest) if standalone else latest,
            )
        if system == BOOK_SEARCH_SYSTEM_PROMPT:  # which laws of a rule book to search
            return BookSearch(laws=[], searches=[])
        if system == BOOK_SKIM_SYSTEM_PROMPT:
            return BookSkim(passages=[])
        if system.startswith(LETTER_SYSTEM_PROMPT):
            if letter is None:
                raise AssertionError("unexpected letter call")
            return letter(messages)
        if qa is None:
            raise AssertionError("unexpected QA call")
        return qa(messages)

    return FakeLLM(handler)


def _calls(llm: FakeLLM, system: str) -> list[Sequence[LLMMessage]]:
    return [c for c in llm.calls if system_of(c).startswith(system)]


def qa_calls(llm: FakeLLM) -> list[Sequence[LLMMessage]]:
    return _calls(llm, QA_SYSTEM_PROMPT)


def letter_calls(llm: FakeLLM) -> list[Sequence[LLMMessage]]:
    return _calls(llm, LETTER_SYSTEM_PROMPT)


def intent_calls(llm: FakeLLM) -> list[Sequence[LLMMessage]]:
    return _calls(llm, INTENT_SYSTEM_PROMPT)


# --- chat test helpers ------------------------------------------------------------


def ready_document(app: FastAPI, tmp_path: Path, pages: list[list[str]] | None = None) -> str:
    content = make_pdf(pages or LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()
    created = upload(TestClient(app), content)
    app.state.container.worker.run_once()
    return str(created["id"])


def chat(
    client: TestClient,
    document_id: str,
    message: str = "How many days of annual leave?",
    **extra: object,
):  # type: ignore[no-untyped-def]
    return client.post(
        f"{API}/chat", json={"document_id": document_id, "message": message, **extra}
    )


def count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(text(f"SELECT count(*) FROM {table}")) or 0)  # noqa: S608


def _latest_message(messages: Sequence[LLMMessage]) -> str:
    user = next(m.content for m in messages if m.role == "user")
    return user.split("Latest message: ", 1)[-1]


def qa_output(
    *,
    answer: str = "",
    citations: Sequence[str] = (),
    claims: Sequence[AnswerClaim] | None = None,
    **fields: Any,
) -> QAModelOutput:
    """A QA reply. `answer` with `citations` is shorthand for a one-claim answer citing them."""
    base: dict[str, Any] = {
        "parts": [],
        "working": "",
        "answerable": True,
        "clarification": "",
        "options": [],
    }
    if claims is None:
        claims = (
            [AnswerClaim(kind="fact", text=answer, citations=list(citations))] if answer else []
        )
    return QAModelOutput(**{**base, **fields, "claims": list(claims)})
