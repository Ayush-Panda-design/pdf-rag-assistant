"""Chunk persistence. Replacing a document's chunks is idempotent, so a job can safely re-run."""

import uuid
from collections.abc import Iterable, Sequence
from itertools import batched

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from app.db.models import Chunk as ChunkRow
from app.rag.ports import Chunk

_BATCH = 200


class ChunkRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def replace_for_document(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        chunks: Sequence[Chunk],
        embeddings: Sequence[Sequence[float]],
    ) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length")
        self._session.execute(
            delete(ChunkRow).where(
                ChunkRow.document_id == document_id, ChunkRow.owner_id == owner_id
            )
        )
        self._session.add_all(
            ChunkRow(
                document_id=document_id,
                owner_id=owner_id,
                chunk_index=chunk.chunk_index,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                section=chunk.section,
                raw_text=chunk.raw_text,
                indexed_text=chunk.indexed_text,
                embedding=list(vector),
            )
            for chunk, vector in zip(chunks, embeddings, strict=True)
        )
        self._session.flush()
        return len(chunks)

    def replace_in_batches(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        rows: Iterable[tuple[Chunk, Sequence[float]]],
    ) -> None:
        """For a whole book: the rows are sent a few at a time and never all held in memory."""
        self._session.execute(
            delete(ChunkRow).where(
                ChunkRow.document_id == document_id, ChunkRow.owner_id == owner_id
            )
        )
        for batch in batched(rows, _BATCH):
            self._session.execute(
                insert(ChunkRow),
                [
                    {
                        "id": uuid.uuid4(),
                        "document_id": document_id,
                        "owner_id": owner_id,
                        "chunk_index": chunk.chunk_index,
                        "page_start": chunk.page_start,
                        "page_end": chunk.page_end,
                        "section": chunk.section,
                        "raw_text": chunk.raw_text,
                        "indexed_text": chunk.indexed_text,
                        "embedding": vector,
                    }
                    for chunk, vector in batch
                ],
            )

    def section_labels(self, *, owner_id: str, document_id: uuid.UUID) -> Sequence[str | None]:
        """The section label of every chunk, in document order."""
        return self._session.scalars(
            select(ChunkRow.section)
            .where(ChunkRow.document_id == document_id, ChunkRow.owner_id == owner_id)
            .order_by(ChunkRow.chunk_index)
        ).all()

    def count(self, *, owner_id: str, document_id: uuid.UUID) -> int:
        return (
            self._session.scalar(
                select(func.count())
                .select_from(ChunkRow)
                .where(ChunkRow.document_id == document_id, ChunkRow.owner_id == owner_id)
            )
            or 0
        )
