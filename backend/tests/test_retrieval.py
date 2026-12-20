"""Hybrid retrieval against real Postgres. Vectors are set by hand so the fusion math is checkable."""

import math
from collections.abc import Sequence

import pytest
from sqlalchemy.orm import Session

from app.rag.ports import Chunk
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.retrieval import PgHybridRetriever
from tests.conftest import DIM


def unit(index: int) -> list[float]:
    vector = [0.0] * DIM
    vector[index] = 1.0
    return vector


def blend(a: list[float], b: list[float]) -> list[float]:
    mixed = [x + y for x, y in zip(a, b, strict=True)]
    norm = math.sqrt(sum(v * v for v in mixed))
    return [v / norm for v in mixed]


class FixedEmbedder:
    """Returns the same query vector for every query."""

    model_name = "fixed"
    dimension = DIM

    def __init__(self, vector: list[float]) -> None:
        self._vector = vector

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector


def chunk(index: int, text: str, page: int = 1) -> Chunk:
    return Chunk(
        chunk_index=index,
        page_start=page,
        page_end=page,
        section=None,
        raw_text=text,
        indexed_text=text,
    )


@pytest.fixture
def seeded(session: Session) -> dict[str, str]:
    """Doc with three chunks. Against the query vector unit(0):
    A is identical (dense rank 1), B is close (rank 2), X is orthogonal (rank 3) but is the
    only chunk containing the word 'zebra' (full-text rank 1)."""
    document = DocumentRepository(session).add(
        owner_id="owner-a", filename="d.pdf", sha256="1" * 64
    )
    ChunkRepository(session).replace_for_document(
        owner_id="owner-a",
        document_id=document.id,
        chunks=[
            chunk(0, "General introduction and overview of the handbook."),
            chunk(1, "Filler words that say nothing in particular.", page=2),
            chunk(2, "The zebra clause applies to all contractors.", page=3),
        ],
        embeddings=[unit(0), blend(unit(0), unit(1)), unit(2)],
    )
    return {"document_id": str(document.id)}


def retriever(session: Session) -> PgHybridRetriever:
    return PgHybridRetriever(session, FixedEmbedder(unit(0)))


def texts(results: list) -> list[str]:  # type: ignore[type-arg]
    return [r.raw_text.split()[1] for r in results]  # second word identifies each chunk


def test_hybrid_fuses_both_rankings(session: Session, seeded: dict[str, str]) -> None:
    results = retriever(session).retrieve(
        query="zebra", document_id=seeded["document_id"], owner_id="owner-a", top_k=3
    )
    # X: 1/61 (full-text rank 1) + 1/63 (dense rank 3) beats A: 1/61 (dense rank 1 only).
    assert [r.page_start for r in results] == [3, 1, 2]
    assert results[0].score == pytest.approx(1 / 61 + 1 / 63)
    assert results[1].score == pytest.approx(1 / 61)
    assert results[2].score == pytest.approx(1 / 62)


def test_dense_mode_orders_by_cosine_similarity(session: Session, seeded: dict[str, str]) -> None:
    results = retriever(session).retrieve(
        query="zebra", document_id=seeded["document_id"], owner_id="owner-a", top_k=3, mode="dense"
    )
    assert [r.page_start for r in results] == [1, 2, 3]
    assert results[0].similarity == pytest.approx(1.0, abs=1e-4)
    assert results[2].similarity == pytest.approx(0.0, abs=1e-4)


def test_fulltext_mode_returns_only_matching_chunks_without_similarity(
    session: Session, seeded: dict[str, str]
) -> None:
    results = retriever(session).retrieve(
        query="zebra",
        document_id=seeded["document_id"],
        owner_id="owner-a",
        top_k=3,
        mode="fulltext",
    )
    assert [r.page_start for r in results] == [3]
    assert results[0].similarity is None


def test_natural_language_question_matches_on_any_term_not_all(
    session: Session, seeded: dict[str, str]
) -> None:
    results = retriever(session).retrieve(
        query="what is the policy for zebra crossings in giraffe territory please",
        document_id=seeded["document_id"],
        owner_id="owner-a",
        top_k=3,
        mode="fulltext",
    )
    assert [r.page_start for r in results] == [3]


def test_stopword_only_query_does_not_break_hybrid(
    session: Session, seeded: dict[str, str]
) -> None:
    results = retriever(session).retrieve(
        query="the of and", document_id=seeded["document_id"], owner_id="owner-a", top_k=3
    )
    assert [r.page_start for r in results] == [1, 2, 3]  # dense results only


def test_top_k_limits_results(session: Session, seeded: dict[str, str]) -> None:
    results = retriever(session).retrieve(
        query="zebra", document_id=seeded["document_id"], owner_id="owner-a", top_k=2
    )
    assert len(results) == 2


def test_other_owner_gets_nothing(session: Session, seeded: dict[str, str]) -> None:
    for mode in ("hybrid", "dense", "fulltext"):
        results = retriever(session).retrieve(
            query="zebra",
            document_id=seeded["document_id"],
            owner_id="owner-b",
            top_k=3,
            mode=mode,  # type: ignore[arg-type]
        )
        assert results == []


def test_results_never_come_from_another_document(session: Session, seeded: dict[str, str]) -> None:
    other = DocumentRepository(session).add(owner_id="owner-a", filename="o.pdf", sha256="2" * 64)
    ChunkRepository(session).replace_for_document(
        owner_id="owner-a",
        document_id=other.id,
        chunks=[chunk(0, "Another zebra document entirely.", page=9)],
        embeddings=[unit(0)],
    )
    results = retriever(session).retrieve(
        query="zebra", document_id=seeded["document_id"], owner_id="owner-a", top_k=10
    )
    assert {r.document_id for r in results} == {seeded["document_id"]}
    assert 9 not in {r.page_start for r in results}


def test_invalid_arguments_are_rejected(session: Session, seeded: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="top_k"):
        retriever(session).retrieve(
            query="x", document_id=seeded["document_id"], owner_id="owner-a", top_k=0
        )
    with pytest.raises(ValueError, match="mode"):
        retriever(session).retrieve(
            query="x",
            document_id=seeded["document_id"],
            owner_id="owner-a",
            top_k=1,
            mode="bogus",  # type: ignore[arg-type]
        )
