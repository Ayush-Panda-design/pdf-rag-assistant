"""Shared helpers for tests that run the whole app against the Postgres test database."""

from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.llm.base import LLMClient
from app.main import create_app
from app.rag.fake_embedder import FakeEmbedder
from tests.conftest import DIM, TEST_DB_URL, make_settings

API = "/api/v1"
OWNER = "demo-owner"


def build_app(
    tmp_path: Path,
    *,
    embedder: FakeEmbedder | None = None,
    llm: LLMClient | None = None,
    **overrides: object,
) -> FastAPI:
    settings = make_settings(
        database_url=TEST_DB_URL,
        embedding_dim=DIM,
        upload_dir=str(tmp_path / "uploads"),
        **overrides,
    )
    return create_app(settings, embedder=embedder or FakeEmbedder(dimension=DIM), llm=llm)


def upload(client: TestClient, content: bytes, name: str = "policy.pdf") -> dict[str, Any]:
    response = client.post(f"{API}/documents", files={"file": (name, content, "application/pdf")})
    return {"status_code": response.status_code, **response.json()}
