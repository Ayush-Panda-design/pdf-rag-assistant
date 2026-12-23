"""RAG pipeline contracts. Each stage can be swapped without touching the others."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True)
class ExtractedPage:
    page_number: int  # 1-based
    text: str


@dataclass(frozen=True)
class Chunk:
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None
    raw_text: str  # shown to users and quoted in citations
    indexed_text: str  # context prefix + raw text; embedded and full-text indexed


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    document_id: str
    page_start: int
    page_end: int
    section: str | None
    raw_text: str
    score: float  # ranking score (RRF for hybrid); only meaningful relative to other results
    similarity: float | None = None  # cosine similarity to the query, comparable across queries
    chunk_index: int | None = None  # position in the document; lets neighbours be found


class PdfLoader(Protocol):
    def load(self, path: Path) -> list[ExtractedPage]: ...


class PdfInspector(Protocol):
    def inspect(self, path: Path, *, max_pages: int) -> int:
        """Check the file is a readable, unencrypted PDF with text and at most max_pages pages,
        without extracting it all; return the page count. Raises the same errors as load."""
        ...


class Chunker(Protocol):
    def chunk(self, pages: Sequence[ExtractedPage], *, title: str) -> list[Chunk]: ...


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


RetrievalMode = Literal["hybrid", "dense", "fulltext"]


class Retriever(Protocol):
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
        """`section` limits the search to one section, or in a manual to one law."""
        ...


class NeighbourFetcher(Protocol):
    """Reads specific chunks by position, so context can include the text around a hit."""

    def fetch_by_index(
        self, *, document_id: str, owner_id: str, indices: Sequence[int]
    ) -> list[RetrievedChunk]: ...
