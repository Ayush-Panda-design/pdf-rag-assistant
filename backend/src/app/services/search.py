"""Retrieval use case. Also home of the guard every document query must pass."""

import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import DocumentNotReady, EmbeddingMismatch
from app.core.timing import StageTimer
from app.rag.ports import Embedder, RetrievalMode, Retriever
from app.repositories.documents import DocumentRepository
from app.schemas.search import SearchHit, SearchResponse

logger = logging.getLogger("app.search")


def ensure_searchable(document: Any, embedder: Embedder) -> None:
    """A document can be queried only when it is ready and was embedded with the model and
    dimension currently configured; vectors from different models are not comparable."""
    if document.status != "ready":
        raise DocumentNotReady()
    if (
        document.embedding_model != embedder.model_name
        or document.embedding_dim != embedder.dimension
    ):
        raise EmbeddingMismatch()


class SearchService:
    def __init__(
        self,
        *,
        session: Session,
        embedder: Embedder,
        retriever_factory: Callable[[Session], Retriever],
        default_top_k: int,
    ) -> None:
        self._documents = DocumentRepository(session)
        self._embedder = embedder
        self._retriever = retriever_factory(session)
        self._default_top_k = default_top_k

    def search(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        query: str,
        top_k: int | None = None,
        mode: RetrievalMode = "hybrid",
    ) -> SearchResponse:
        document = self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        ensure_searchable(document, self._embedder)

        timer = StageTimer()
        with timer.stage("retrieval"):
            chunks = self._retriever.retrieve(
                query=query,
                document_id=str(document_id),
                owner_id=document.owner_id,
                top_k=top_k or self._default_top_k,
                mode=mode,
            )
        logger.info(
            "search",
            extra={
                "ctx": {
                    "document_id": str(document_id),
                    "mode": mode,
                    "results": len(chunks),
                    "query_chars": len(query),  # the query text itself is not logged
                    "timings_ms": timer.timings_ms,
                }
            },
        )
        return SearchResponse(
            query=query,
            mode=mode,
            results=[
                SearchHit(
                    chunk_id=c.chunk_id,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    section=c.section,
                    text=c.raw_text,
                    score=c.score,
                    similarity=c.similarity,
                )
                for c in chunks
            ],
        )
