"""Search endpoint, context builder, and evaluation metrics."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from eval.metrics import (
    page_hit,
    percentile,
    recall_at_k,
    reciprocal_rank,
    suggest_similarity_floor,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.deps import get_current_owner
from app.rag.context import build_context, estimate_tokens
from app.rag.ports import RetrievedChunk
from tests.helpers import API, build_app, upload
from tests.pdf_fixtures import LEAVE_POLICY, make_pdf


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents CASCADE"))


@pytest.fixture
def app(engine: Engine, tmp_path: Path) -> Iterator[FastAPI]:
    yield build_app(tmp_path)


@pytest.fixture
def ready_document(app: FastAPI, tmp_path: Path) -> str:
    content = make_pdf(LEAVE_POLICY, tmp_path / "policy.pdf").read_bytes()
    created = upload(TestClient(app), content)
    app.state.container.worker.run_once()
    return str(created["id"])


def search(client: TestClient, document_id: str, **body: object):  # type: ignore[no-untyped-def]
    return client.post(f"{API}/documents/{document_id}/search", json=body)


# --- endpoint ---------------------------------------------------------------------------------


def test_search_returns_relevant_chunks_with_pages_and_scores(
    app: FastAPI, ready_document: str
) -> None:
    response = search(TestClient(app), ready_document, query="twenty days of paid annual leave")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "hybrid"
    top = body["results"][0]
    assert top["page_start"] == 1 and "annual leave" in top["text"]
    assert top["score"] > 0 and top["similarity"] is not None


def test_top_k_and_mode_are_respected(app: FastAPI, ready_document: str) -> None:
    client = TestClient(app)
    one = search(client, ready_document, query="leave", top_k=1).json()
    assert len(one["results"]) == 1
    fulltext = search(client, ready_document, query="leave", mode="fulltext").json()
    assert fulltext["mode"] == "fulltext"
    assert all(hit["similarity"] is None for hit in fulltext["results"])


@pytest.mark.parametrize(
    "body",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 1001},
        {"query": "ok", "top_k": 0},
        {"query": "ok", "top_k": 21},
        {"query": "ok", "mode": "bogus"},
        {},
    ],
)
def test_invalid_search_requests_are_rejected(
    app: FastAPI, ready_document: str, body: dict[str, object]
) -> None:
    response = search(TestClient(app), ready_document, **body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_search_before_processing_finishes_is_a_conflict(app: FastAPI, tmp_path: Path) -> None:
    client = TestClient(app)
    created = upload(client, make_pdf(LEAVE_POLICY, tmp_path / "p.pdf").read_bytes())
    response = search(client, created["id"], query="leave")  # worker has not run yet
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DOCUMENT_NOT_READY"


@pytest.mark.parametrize(
    "assignment", ["embedding_model = 'some-other-model'", "embedding_dim = 3"]
)
def test_document_embedded_with_a_different_model_is_refused(
    app: FastAPI, ready_document: str, engine: Engine, assignment: str
) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE documents SET {assignment}"))  # noqa: S608
    response = search(TestClient(app), ready_document, query="leave")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "EMBEDDING_MISMATCH"


def test_search_is_scoped_to_the_owner(app: FastAPI, ready_document: str) -> None:
    client = TestClient(app)
    app.dependency_overrides[get_current_owner] = lambda: "someone-else"
    response = search(client, ready_document, query="leave")
    assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


def test_search_on_unknown_document_is_not_found(app: FastAPI) -> None:
    response = search(TestClient(app), "00000000-0000-0000-0000-000000000000", query="leave")
    assert response.status_code == 404


# --- context builder --------------------------------------------------------------------------


def make_chunk(text_: str, n: int = 0) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"c{n}",
        document_id="d",
        page_start=1,
        page_end=1,
        section=None,
        raw_text=text_,
        score=1.0,
    )


def test_context_keeps_ranked_order_and_assigns_short_source_ids() -> None:
    chunks = [make_chunk("alpha " * 20, 0), make_chunk("beta " * 20, 1)]
    items = build_context(chunks, max_tokens=1000)
    assert [i.source_id for i in items] == ["S1", "S2"]
    assert [i.chunk.chunk_id for i in items] == ["c0", "c1"]


def test_context_never_exceeds_the_budget_or_cuts_a_chunk() -> None:
    chunks = [make_chunk("word " * 100, n) for n in range(10)]  # ~125 tokens each + overhead
    items = build_context(chunks, max_tokens=400)
    used = sum(estimate_tokens(i.chunk.raw_text) + 24 for i in items)
    assert 0 < len(items) < 10 and used <= 400
    assert all(i.chunk.raw_text == "word " * 100 for i in items)  # whole chunks only


def test_oversized_chunk_is_skipped_so_a_smaller_one_can_still_fit() -> None:
    chunks = [make_chunk("x" * 4000, 0), make_chunk("small chunk", 1)]
    assert [i.chunk.chunk_id for i in build_context(chunks, max_tokens=200)] == ["c1"]


def test_context_is_empty_when_nothing_fits() -> None:
    assert build_context([make_chunk("x" * 4000)], max_tokens=50) == []


# --- metrics ----------------------------------------------------------------------------------


def test_recall_counts_evidence_found_in_top_k() -> None:
    texts = ["nothing here", "the cat sat", "on the mat today"]
    evidence = ["the cat sat", "on the mat"]
    assert recall_at_k(texts, evidence, 1) == 0.0
    assert recall_at_k(texts, evidence, 2) == 0.5
    assert recall_at_k(texts, evidence, 3) == 1.0


def test_recall_ignores_case_and_whitespace_differences() -> None:
    assert recall_at_k(["Twenty   DAYS\nof leave"], ["twenty days of leave"], 1) == 1.0


def test_recall_needs_evidence() -> None:
    with pytest.raises(ValueError, match="evidence"):
        recall_at_k(["x"], [], 1)


def test_reciprocal_rank_and_page_hit() -> None:
    texts = ["a", "b needle b", "c"]
    assert reciprocal_rank(texts, ["needle"]) == 0.5
    assert reciprocal_rank(texts, ["missing"]) == 0.0
    assert page_hit([(1, 1), (2, 3)], [3], 2) == 1.0
    assert page_hit([(1, 1), (2, 3)], [3], 1) == 0.0


def test_percentile_and_similarity_floor() -> None:
    assert percentile([1, 2, 3, 4, 5], 0.5) == 3
    assert percentile([], 0.95) == 0.0
    floor, why = suggest_similarity_floor([0.6, 0.7], [0.2, 0.3])
    assert floor == pytest.approx(0.45) and "Separable" in why
    floor, why = suggest_similarity_floor([0.3, 0.7], [0.5])
    assert floor is None and "Overlap" in why
