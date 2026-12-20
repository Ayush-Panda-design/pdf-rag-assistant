"""Document use cases: reading and deleting. Everything is scoped to the calling owner."""

import logging
import uuid

from sqlalchemy.orm import Session

from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.schemas.documents import DocumentView
from app.services.suggestions import suggest_topics
from app.storage.ports import FileStorage

logger = logging.getLogger(__name__)


class DocumentService:
    def __init__(self, session: Session, storage: FileStorage) -> None:
        self._session = session
        self._documents = DocumentRepository(session)
        self._chunks = ChunkRepository(session)
        self._storage = storage

    def get(self, *, owner_id: str, document_id: uuid.UUID) -> DocumentView:
        return DocumentView.model_validate(
            self._documents.get(owner_id=owner_id, document_id=document_id)
        )

    def list_documents(self, *, owner_id: str) -> list[DocumentView]:
        return [
            DocumentView.model_validate(d)
            for d in self._documents.list_for_owner(owner_id=owner_id)
        ]

    def topics(self, *, owner_id: str, document_id: uuid.UUID) -> list[str]:
        """Section headings worth asking about, shown as starter questions for this document."""
        self._documents.get(owner_id=owner_id, document_id=document_id)  # 404 if not theirs
        return suggest_topics(
            self._chunks.section_labels(owner_id=owner_id, document_id=document_id)
        )

    def delete(self, *, owner_id: str, document_id: uuid.UUID) -> None:
        """Delete a document with its chunks, chats and file, so the PDF can be uploaded again."""
        storage_key = self._documents.delete(owner_id=owner_id, document_id=document_id)
        self._session.commit()
        if storage_key is not None:
            try:
                self._storage.delete(storage_key)
            except OSError:
                # The records are already gone; a leftover file is harmless, so don't fail.
                logger.warning("document_file_not_removed", extra={"ctx": {"key": storage_key}})
