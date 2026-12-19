"""Document data access. Every function requires owner_id; there is no unscoped query."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Document


class DocumentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, *, owner_id: str, filename: str, sha256: str) -> Document:
        document = Document(owner_id=owner_id, filename=filename, sha256=sha256)
        self._session.add(document)
        self._session.flush()
        return document

    def get(self, *, owner_id: str, document_id: uuid.UUID) -> Document:
        """Another owner's document is reported as not found, never as forbidden."""
        document = self._session.scalar(
            select(Document).where(Document.id == document_id, Document.owner_id == owner_id)
        )
        if document is None:
            raise NotFoundError("Document not found.")
        return document

    def find_by_sha256(self, *, owner_id: str, sha256: str) -> Document | None:
        return self._session.scalar(
            select(Document).where(Document.owner_id == owner_id, Document.sha256 == sha256)
        )

    def list_for_owner(self, *, owner_id: str) -> Sequence[Document]:
        return self._session.scalars(
            select(Document).where(Document.owner_id == owner_id).order_by(Document.created_at)
        ).all()
