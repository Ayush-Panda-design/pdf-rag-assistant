"""Built-in books in the database. They belong to LIBRARY_OWNER, which is no person's id: anyone
may read them (DocumentRepository.get_readable) and nobody can change or delete them."""

import uuid
from collections.abc import Collection

from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.db.models import LIBRARY_OWNER, Document
from app.rag.library import LibraryBook
from app.repositories.chunks import ChunkRepository
from app.repositories.drafts import DocumentPageRepository


class LibraryRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock(self) -> None:
        """Held until the transaction ends, so two servers starting together load a book once."""
        self._session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('library', 0))"))

    def is_loaded(self, book: LibraryBook) -> bool:
        row = self._session.get(Document, book.document_id, populate_existing=True)
        return row is not None and row.sha256 == book.digest

    def announce(self, book: LibraryBook) -> None:
        """Show a book that was never loaded as being prepared. A newer edition of a loaded one
        leaves the old edition in use until the new one is complete."""
        not_loaded = f"not loaded: {book.slug}"
        row = self._session.get(Document, book.document_id)
        if row is None:
            row = Document(id=book.document_id, owner_id=LIBRARY_OWNER, sha256=not_loaded)
            self._session.add(row)
        if row.sha256 == not_loaded:
            row.status = "processing"
        row.filename, row.page_count = book.filename, book.page_count
        self._session.flush()

    def load(self, book: LibraryBook) -> None:
        """Replace everything the database holds of the book, in the caller's transaction."""
        ChunkRepository(self._session).replace_in_batches(
            owner_id=LIBRARY_OWNER, document_id=book.document_id, rows=book.chunks()
        )
        DocumentPageRepository(self._session).replace_for_document(
            document_id=book.document_id, pages=book.pages()
        )
        self.publish(book)

    def publish(self, book: LibraryBook) -> None:
        row = self._session.get_one(Document, book.document_id)
        row.sha256, row.status, row.error = book.digest, "ready", None
        row.filename, row.page_count = book.filename, book.page_count
        row.embedding_model, row.embedding_dim = book.embedding_model, book.embedding_dim
        self._session.flush()

    def hide_all_but(self, document_ids: Collection[uuid.UUID]) -> None:
        """Books this version cannot use: a "failed" book is shown to nobody. The rows are kept,
        because people's chats hang on them."""
        self._session.execute(
            update(Document)
            .where(Document.owner_id == LIBRARY_OWNER, Document.id.not_in(document_ids))
            .values(status="failed", error="This version of the app cannot use this book.")
        )
