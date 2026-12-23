"""Document use cases: reading and deleting. Everything is scoped to the calling owner, who may
also read the books built into the app."""

import logging
import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, StorageUnavailable
from app.rag.library import BookPages
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.drafts import DocumentPageRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.outbox import OutboxRepository
from app.schemas.documents import DocumentProgress, DocumentView, PageView
from app.services.suggestions import suggest_topics
from app.storage.ports import FileStorage
from app.workflow.events import DOCUMENT_DELETED

logger = logging.getLogger(__name__)


class DocumentService:
    def __init__(
        self,
        session: Session,
        storage: FileStorage,
        *,
        book_topics: Mapping[uuid.UUID, Sequence[str]] | None = None,
        book_pages: BookPages | None = None,
    ) -> None:
        self._book_topics = book_topics or {}
        self._book_pages = book_pages
        self._session = session
        self._documents = DocumentRepository(session)
        self._chunks = ChunkRepository(session)
        self._storage = storage

    def get(self, *, owner_id: str, document_id: uuid.UUID) -> DocumentView:
        document = DocumentView.model_validate(
            self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        )
        return self._with_progress([document])[0]

    def list_documents(self, *, owner_id: str) -> list[DocumentView]:
        return self._with_progress(
            [
                DocumentView.model_validate(d)
                for d in self._documents.list_readable(owner_id=owner_id)
            ]
        )

    def _with_progress(self, documents: list[DocumentView]) -> list[DocumentView]:
        progress = PostgresJobQueue(self._session).progress_of(
            [d.id for d in documents if d.status == "processing"]
        )
        return [
            d.model_copy(
                update={
                    "progress": DocumentProgress(
                        percent=p.done * 100 // p.total if p.total else 0, paused=p.paused
                    )
                }
            )
            if (p := progress.get(d.id)) is not None and (p.total or p.paused)
            else d
            for d in documents
        ]

    def topics(self, *, owner_id: str, document_id: uuid.UUID) -> list[str]:
        """Section headings worth asking about, shown as starter questions for this document."""
        self._documents.get_readable(owner_id=owner_id, document_id=document_id)  # or 404
        if document_id in self._book_topics:
            return list(self._book_topics[document_id])
        return suggest_topics(
            self._chunks.section_labels(owner_id=owner_id, document_id=document_id)
        )

    def page(self, *, owner_id: str, document_id: uuid.UUID, page: int) -> PageView:
        document = self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        if document.owner_id != owner_id:
            text = self._book_pages.text(document_id, page) if self._book_pages else None
        else:
            pages = DocumentPageRepository(self._session).pages(
                owner_id=owner_id, document_id=document_id
            )
            text = dict(pages).get(page)
        if text is None:
            raise NotFoundError("Page not found.")
        return PageView(page=page, page_count=document.page_count, text=text)

    def delete(self, *, owner_id: str, document_id: uuid.UUID) -> None:
        """Delete a document with its chunks, chats and file, so the PDF can be uploaded again.

        The rows go, and a `document_deleted` event is written, in one transaction. The file is
        then removed straight away if the store answers; either way the event's consumer
        removes it (again, harmlessly) and keeps retrying while the store is down, so the
        records and the file cannot stay out of step. 404 for a document already deleted."""
        storage_key = self._documents.delete(owner_id=owner_id, document_id=document_id)
        if storage_key is not None:
            OutboxRepository(self._session).emit(
                kind=DOCUMENT_DELETED,
                aggregate_type="document",
                aggregate_id=str(document_id),
                payload={"storage_key": storage_key},
            )
        self._session.commit()
        if storage_key is None:
            return
        try:
            self._storage.delete(storage_key)
        except (OSError, StorageUnavailable) as exc:
            logger.warning(
                "document_file_delete_deferred",
                extra={"ctx": {"key": storage_key, "reason": _reason(exc)}},
            )


def _reason(exc: Exception) -> str:
    return exc.reason if isinstance(exc, StorageUnavailable) else type(exc).__name__
