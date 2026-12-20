"""Shared by both responders: retrieve for a query, gate on relevance, pack the context."""

from dataclasses import dataclass, field
from typing import Literal

from app.core.timing import StageTimer
from app.prompt import ContextBlock
from app.rag.context import ContextItem, build_context
from app.rag.ports import RetrievedChunk, Retriever
from app.schemas.chat import CitationView

Skip = Literal["below_similarity_floor", "context_empty"]


@dataclass
class GroundingContext:
    items: list[ContextItem] = field(default_factory=list)
    retrieved: int = 0
    skip: Skip | None = None  # set when the model should not be called at all
    timings_ms: dict[str, float] = field(default_factory=dict)

    def blocks(self) -> list[ContextBlock]:
        return [
            ContextBlock(
                source_id=i.source_id,
                page_start=i.chunk.page_start,
                page_end=i.chunk.page_end,
                text=i.chunk.raw_text,
            )
            for i in self.items
        ]


class ContextProvider:
    def __init__(
        self,
        *,
        retriever: Retriever,
        top_k: int,
        min_similarity: float | None,
        context_max_tokens: int,
    ) -> None:
        self._retriever = retriever
        self._top_k = top_k
        self._min_similarity = min_similarity
        self._context_max_tokens = context_max_tokens

    def fetch(self, *, query: str, owner_id: str, document_id: str) -> GroundingContext:
        timer = StageTimer()
        with timer.stage("retrieval"):
            chunks = self._retriever.retrieve(
                query=query, document_id=document_id, owner_id=owner_id, top_k=self._top_k
            )
        result = GroundingContext(retrieved=len(chunks), timings_ms=timer.timings_ms)
        if not self._is_relevant(chunks):
            result.skip = "below_similarity_floor"
            return result
        result.items = build_context(chunks, max_tokens=self._context_max_tokens)
        if not result.items:
            result.skip = "context_empty"
        return result

    def _is_relevant(self, chunks: list[RetrievedChunk]) -> bool:
        """No results, or a best match below the similarity floor, means the document most
        likely does not cover the request, so the model is not called at all."""
        if not chunks:
            return False
        if self._min_similarity is None:
            return True
        return max((c.similarity or 0.0) for c in chunks) >= self._min_similarity


def citation_view(item: ContextItem) -> CitationView:
    """User-facing citation built from our own record of the chunk, never from model text."""
    chunk = item.chunk
    return CitationView(
        source_id=item.source_id,
        chunk_id=chunk.chunk_id,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        section=chunk.section,
        excerpt=chunk.raw_text,
    )
