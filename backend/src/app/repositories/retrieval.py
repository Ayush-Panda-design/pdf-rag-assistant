"""Hybrid retrieval in one SQL query: pgvector cosine search + Postgres full-text search,
fused with Reciprocal Rank Fusion (RRF). Always scoped to one document and one owner.

RRF scores a chunk as the sum of 1 / (k + rank) over each ranked list it appears in, so a
chunk found by both searches outranks one found by only a single search, without having to
compare cosine similarity and text rank, which are on different scales.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.rag.ports import Embedder, RetrievalMode, RetrievedChunk

_DENSE_CTE = """
dense AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> CAST(:qvec AS vector)) AS rnk
    FROM chunks
    WHERE document_id = :document_id AND owner_id = :owner_id
      AND (CAST(:section AS text) IS NULL OR section = :section)
    ORDER BY embedding <=> CAST(:qvec AS vector)
    LIMIT :candidates
)"""

# Natural-language questions contain many words a chunk will not, so terms are OR-ed
# (plainto_tsquery ANDs them) and ranking lets the chunk with most matches win.
_FULLTEXT_CTE = """
fts AS (
    SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(tsv, q.query) DESC) AS rnk
    FROM chunks,
         LATERAL (
             SELECT to_tsquery(
                 'english',
                 replace(CAST(plainto_tsquery('english', :query) AS text), '&', '|')
             ) AS query
         ) AS q
    WHERE document_id = :document_id AND owner_id = :owner_id AND tsv @@ q.query
      AND (CAST(:section AS text) IS NULL OR section = :section)
    ORDER BY ts_rank_cd(tsv, q.query) DESC
    LIMIT :candidates
)"""

_FUSED = {
    "hybrid": """
fused AS (
    SELECT COALESCE(d.id, f.id) AS id,
           COALESCE(1.0 / (:rrf_k + d.rnk), 0) + COALESCE(1.0 / (:rrf_k + f.rnk), 0) AS score
    FROM dense d FULL OUTER JOIN fts f ON d.id = f.id
)""",
    "dense": "fused AS (SELECT id, 1.0 / (:rrf_k + rnk) AS score FROM dense)",
    "fulltext": "fused AS (SELECT id, 1.0 / (:rrf_k + rnk) AS score FROM fts)",
}

_CTES = {
    "hybrid": (_DENSE_CTE, _FULLTEXT_CTE),
    "dense": (_DENSE_CTE,),
    "fulltext": (_FULLTEXT_CTE,),
}


def _vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in vector) + "]"


class PgHybridRetriever:
    def __init__(
        self,
        session: Session,
        embedder: Embedder,
        *,
        rrf_k: int = 60,
        min_candidates: int = 30,
    ) -> None:
        self._session = session
        self._embedder = embedder
        self._rrf_k = rrf_k
        self._min_candidates = min_candidates
        self._vectors: dict[str, str] = {}  # one wording is searched in several laws

    def _vector(self, query: str) -> str:
        if query not in self._vectors:
            self._vectors[query] = _vector_literal(self._embedder.embed_query(query))
        return self._vectors[query]

    def retrieve(
        self,
        *,
        query: str,
        document_id: str,
        owner_id: str,
        top_k: int,
        mode: RetrievalMode = "hybrid",
        section: str | None = None,
    ) -> list[RetrievedChunk]:
        if top_k <= 0:
            raise ValueError("top_k must be positive")
        if mode not in _FUSED:
            raise ValueError(f"unknown retrieval mode: {mode}")

        uses_vector = mode != "fulltext"
        params: dict[str, object] = {
            "document_id": uuid.UUID(document_id),
            "owner_id": owner_id,
            "query": query,
            "candidates": max(self._min_candidates, top_k * 5),
            "rrf_k": self._rrf_k,
            "top_k": top_k,
            "qvec": self._vector(query) if uses_vector else None,
            "section": section,
        }
        similarity = "1 - (c.embedding <=> CAST(:qvec AS vector))" if uses_vector else "NULL"
        sql = f"""
            WITH {", ".join(_CTES[mode])}, {_FUSED[mode]}
            SELECT c.id, c.document_id, c.page_start, c.page_end, c.section, c.raw_text,
                   c.chunk_index,
                   fused.score, {similarity} AS similarity
            FROM fused JOIN chunks c ON c.id = fused.id
            ORDER BY fused.score DESC, c.chunk_index
            LIMIT :top_k
        """  # noqa: S608 - only fixed fragments are interpolated; every value is a bind parameter

        if uses_vector:
            # Without this, a filtered HNSW search can return too few rows when the table holds
            # many documents. Requires pgvector >= 0.8.
            self._session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        rows = self._session.execute(text(sql), params).all()
        return [
            RetrievedChunk(
                chunk_id=str(row.id),
                document_id=str(row.document_id),
                page_start=row.page_start,
                page_end=row.page_end,
                section=row.section,
                raw_text=row.raw_text,
                score=float(row.score),
                similarity=None if row.similarity is None else float(row.similarity),
                chunk_index=row.chunk_index,
            )
            for row in rows
        ]


class PgChunkReader:
    """Fetches chunks by position within one document, always scoped to the owner."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def fetch_by_index(
        self, *, document_id: str, owner_id: str, indices: Sequence[int]
    ) -> list[RetrievedChunk]:
        if not indices:
            return []
        rows = self._session.execute(
            text(
                """
                SELECT id, document_id, page_start, page_end, section, raw_text, chunk_index
                FROM chunks
                WHERE document_id = :document_id AND owner_id = :owner_id
                  AND chunk_index = ANY(:indices)
                ORDER BY chunk_index
                """
            ),
            {
                "document_id": uuid.UUID(document_id),
                "owner_id": owner_id,
                "indices": list(indices),
            },
        ).all()
        return [
            RetrievedChunk(
                chunk_id=str(row.id),
                document_id=str(row.document_id),
                page_start=row.page_start,
                page_end=row.page_end,
                section=row.section,
                raw_text=row.raw_text,
                score=0.0,  # not ranked: included only because it sits next to a ranked hit
                chunk_index=row.chunk_index,
            )
            for row in rows
        ]
