"""Read-side document use cases. Everything is scoped to the calling owner."""

import uuid

from sqlalchemy.orm import Session

from app.repositories.documents import DocumentRepository
from app.schemas.documents import DocumentView


class DocumentService:
    def __init__(self, session: Session) -> None:
        self._documents = DocumentRepository(session)

    def get(self, *, owner_id: str, document_id: uuid.UUID) -> DocumentView:
        return DocumentView.model_validate(
            self._documents.get(owner_id=owner_id, document_id=document_id)
        )

    def list_documents(self, *, owner_id: str) -> list[DocumentView]:
        return [
            DocumentView.model_validate(d)
            for d in self._documents.list_for_owner(owner_id=owner_id)
        ]
