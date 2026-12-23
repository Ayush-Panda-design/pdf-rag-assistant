"""Document data access. Every function requires owner_id; there is no unscoped query.

`get` finds only the owner's own documents and is what anything that changes one must use. The
`readable` functions also find the books built into the app, which everyone may read. Text and
chunks are stored under the document's own owner_id, so read them with `document.owner_id`."""

import uuid
from collections.abc import Sequence

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import LIBRARY_OWNER, Document

# The row itself, for the services that hold one without knowing the database layer.
DocumentRow = Document


def _readable_by(owner_id: str) -> ColumnElement[bool]:
    return or_(
        Document.owner_id == owner_id,
        and_(Document.owner_id == LIBRARY_OWNER, Document.status.in_(["ready", "processing"])),
    )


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

    def get_readable(self, *, owner_id: str, document_id: uuid.UUID) -> Document:
        """One of the owner's documents or a built-in book."""
        document = self._session.scalar(
            select(Document).where(Document.id == document_id, _readable_by(owner_id))
        )
        if document is None:
            raise NotFoundError("Document not found.")
        return document

    def attach_file(
        self, *, owner_id: str, document_id: uuid.UUID, storage_key: str, page_count: int
    ) -> None:
        document = self.get(owner_id=owner_id, document_id=document_id)
        document.storage_key = storage_key
        document.page_count = page_count
        self._session.flush()

    def mark_ready(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        page_count: int,
        embedding_model: str,
        embedding_dim: int,
    ) -> None:
        document = self.get(owner_id=owner_id, document_id=document_id)
        document.status = "ready"
        document.error = None
        document.page_count = page_count
        document.embedding_model = embedding_model
        document.embedding_dim = embedding_dim
        self._session.flush()

    def mark_failed(self, *, owner_id: str, document_id: uuid.UUID, error: str) -> None:
        document = self.get(owner_id=owner_id, document_id=document_id)
        document.status = "failed"
        document.error = error
        self._session.flush()

    def reset_for_retry(self, *, owner_id: str, document_id: uuid.UUID) -> None:
        document = self.get(owner_id=owner_id, document_id=document_id)
        document.status = "processing"
        document.error = None
        self._session.flush()

    def find_by_sha256(self, *, owner_id: str, sha256: str) -> Document | None:
        return self._session.scalar(
            select(Document).where(Document.owner_id == owner_id, Document.sha256 == sha256)
        )

    def delete(self, *, owner_id: str, document_id: uuid.UUID) -> str | None:
        """Remove the document. The database cascades to its chunks, jobs, chats and messages.

        Returns the storage key of the uploaded file so the caller can remove it too.
        """
        document = self.get(owner_id=owner_id, document_id=document_id)
        storage_key = document.storage_key
        self._session.delete(document)
        self._session.flush()
        return storage_key

    def count_for_owner(self, *, owner_id: str) -> int:
        return int(
            self._session.scalar(
                select(func.count(Document.id)).where(Document.owner_id == owner_id)
            )
            or 0
        )

    def list_for_owner(self, *, owner_id: str) -> Sequence[Document]:
        return self._session.scalars(
            select(Document).where(Document.owner_id == owner_id).order_by(Document.created_at)
        ).all()

    def list_readable(self, *, owner_id: str) -> Sequence[Document]:
        """Built-in books first, then the owner's documents, oldest first."""
        return self._session.scalars(
            select(Document)
            .where(_readable_by(owner_id))
            .order_by((Document.owner_id == LIBRARY_OWNER).desc(), Document.created_at)
        ).all()
