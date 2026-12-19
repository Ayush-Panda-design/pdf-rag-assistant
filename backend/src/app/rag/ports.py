"""RAG pipeline contracts. Each stage can be swapped without touching the others."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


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
    score: float


class PdfLoader(Protocol):
    def load(self, path: Path) -> list[ExtractedPage]: ...


class Chunker(Protocol):
    def chunk(self, pages: Sequence[ExtractedPage], *, title: str) -> list[Chunk]: ...


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class Retriever(Protocol):
    def retrieve(
        self, *, query: str, document_id: str, owner_id: str, top_k: int
    ) -> list[RetrievedChunk]: ...
