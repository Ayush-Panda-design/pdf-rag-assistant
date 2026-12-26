"""Shared by both responders: retrieve for a query, gate on relevance, pack the context."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.core.text import gist
from app.core.timing import StageTimer
from app.drafting.rules import Rule
from app.prompt import ContextBlock
from app.rag.context import (
    ContextItem,
    build_context,
    build_expanded_context,
    neighbour_indices,
)
from app.rag.ports import NeighbourFetcher, RetrievedChunk, Retriever
from app.schemas.chat import CitationView
from app.schemas.drafts import RuleView
from app.services.book_reader import BookReader
from app.services.turn import GenerationRecord

Skip = Literal["below_similarity_floor", "context_empty"]
_QUERY_CHARS = 2000  # a search works on the subject, not on every detail of a long message


@dataclass
class GroundingContext:
    items: list[ContextItem] = field(default_factory=list)
    retrieved: int = 0
    expanded: int = 0  # neighbouring chunks added around the best hits
    skip: Skip | None = None  # set when the model should not be called at all
    timings_ms: dict[str, float] = field(default_factory=dict)
    generations: list[GenerationRecord] = field(default_factory=list)  # that chose where to look
    closest: list[ContextItem] = field(default_factory=list)  # to show when there is no answer
    from_book: bool = False  # the open document is a built-in rule book: name each source's law

    def chunk_ids(self) -> list[str]:
        return [i.chunk.chunk_id for i in self.items]

    def source_ids(self) -> list[str]:
        return [i.source_id for i in self.items]

    def blocks(self) -> list[ContextBlock]:
        return [
            ContextBlock(
                source_id=i.source_id,
                page_start=i.chunk.page_start,
                page_end=i.chunk.page_end,
                text=i.chunk.raw_text,
                section=i.chunk.section,
                rulebook=i.book,
            )
            for i in self.items
        ]

    def laws(self) -> dict[str, list[str]]:
        """The source ids of every law of an open rule book, by the law's title."""
        by_law: dict[str, list[str]] = {}
        for item in self.items if self.from_book else []:
            if item.chunk.section:
                by_law.setdefault(item.chunk.section, []).append(item.source_id)
        return by_law

    def add_rules(self, found: Sequence[tuple[str, RetrievedChunk]]) -> None:
        """Passages of a rule book, after the document's own and numbered on from them."""
        first = len(self.items) + 1
        self.items += [
            ContextItem(source_id=f"S{n}", chunk=chunk, book=book)
            for n, (book, chunk) in enumerate(found, start=first)
        ]


class ContextProvider:
    def __init__(
        self,
        *,
        retriever: Retriever,
        top_k: int,
        min_similarity: float | None,
        context_max_tokens: int,
        neighbours: NeighbourFetcher | None = None,
        expand_top: int = 3,
        neighbour_window: int = 1,
        books: BookReader | None = None,
    ) -> None:
        self._retriever = retriever
        self._top_k = top_k
        self._min_similarity = min_similarity
        self._context_max_tokens = context_max_tokens
        self._neighbours = neighbours
        self._expand_top = expand_top
        self._neighbour_window = neighbour_window
        self._books = books

    def fetch(self, *, query: str, owner_id: str, document_id: str) -> GroundingContext:
        query = gist(query, _QUERY_CHARS)
        book = self._books.book(document_id) if self._books else None
        if self._books is not None and book is not None:
            reading = self._books.read(book, query)
            return GroundingContext(
                items=reading.items,
                retrieved=reading.retrieved,
                expanded=sum(1 for i in reading.items if i.chunk.score == 0.0),
                skip=None if reading.items else "context_empty",
                timings_ms=reading.timings_ms,
                generations=reading.generations,
                closest=reading.closest,
                from_book=True,
            )
        timer = StageTimer()
        with timer.stage("retrieval"):
            chunks = self._retriever.retrieve(
                query=query, document_id=document_id, owner_id=owner_id, top_k=self._top_k
            )
        result = GroundingContext(retrieved=len(chunks), timings_ms=timer.timings_ms)
        if not self._is_relevant(chunks):
            result.skip = "below_similarity_floor"
            return result
        extra: list[RetrievedChunk] = []
        if self._neighbours is not None:
            wanted = neighbour_indices(
                chunks, expand_top=self._expand_top, window=self._neighbour_window
            )
            with timer.stage("neighbours"):
                extra = self._neighbours.fetch_by_index(
                    document_id=document_id, owner_id=owner_id, indices=wanted
                )
        if extra:
            result.items = build_expanded_context(
                chunks, extra, max_tokens=self._context_max_tokens
            )
            result.expanded = sum(1 for i in result.items if i.chunk.score == 0.0)
        else:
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


def rule_view(source_id: str, rule: Rule | RuleView) -> CitationView:
    """The page of the manual that a rule stands on. It is found again by the book's name."""
    return CitationView(
        source_id=source_id,
        chunk_id="",
        page_start=rule.page,
        page_end=rule.page,
        section=rule.law,
        excerpt=rule.excerpt,
        book=rule.book,
    )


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
        book=item.book,
        document_id=uuid.UUID(chunk.document_id),
    )
