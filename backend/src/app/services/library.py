"""Puts the built-in books into the database when the app starts. No AI service is called."""

import logging
import threading
import time
from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.rag.library import LibraryBook, LibraryDamaged
from app.rag.ports import Embedder
from app.repositories.library import LibraryRepository

logger = logging.getLogger("app.library")

_ATTEMPTS = 5
_RETRY_SECONDS = 10.0


class LibraryLoader:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        embedder: Embedder,
        books: Sequence[LibraryBook],
        retry_seconds: float = _RETRY_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._embedder = embedder
        self._books = books
        self._retry_seconds = retry_seconds

    def start(self, stop: threading.Event) -> threading.Thread:
        """In the background: the first load takes a while, and the app must answer meanwhile."""
        thread = threading.Thread(target=self.run, args=(stop,), name="library", daemon=True)
        thread.start()
        return thread

    def run(self, stop: threading.Event) -> None:
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                self.load()
                return
            except LibraryDamaged as exc:
                logger.error("library_damaged", extra={"ctx": {"file": str(exc)}})
                return
            except Exception:  # the database may still be waking up
                logger.exception("library_load_failed", extra={"ctx": {"attempt": attempt}})
            if stop.wait(self._retry_seconds * attempt):
                return

    def load(self) -> None:
        """Safe to repeat: a book already loaded is only made visible again."""
        usable = [b for b in self._books if self._is_searchable(b)]
        for book in self._books:
            if book not in usable:
                # Vectors of different models cannot be compared, so the book would find nothing.
                logger.warning(
                    "library_book_needs_other_embeddings",
                    extra={"ctx": {"book": book.slug, "made_with": book.embedding_model}},
                )
        with self._session_factory() as session:
            library = LibraryRepository(session)
            library.lock()
            library.hide_all_but([b.document_id for b in usable])
            missing = [b for b in usable if not library.is_loaded(b)]
            for book in usable:
                if book in missing:
                    library.announce(book)
                else:
                    library.publish(book)
            session.commit()
        for book in missing:
            started = time.perf_counter()
            with self._session_factory() as session:
                library = LibraryRepository(session)
                library.lock()
                if library.is_loaded(book):  # another server was quicker
                    continue
                library.load(book)
                session.commit()
            logger.info(
                "library_book_loaded",
                extra={
                    "ctx": {
                        "book": book.slug,
                        "chunks": book.chunk_count,
                        "seconds": round(time.perf_counter() - started, 1),
                    }
                },
            )

    def _is_searchable(self, book: LibraryBook) -> bool:
        return (book.embedding_model, book.embedding_dim) == (
            self._embedder.model_name,
            self._embedder.dimension,
        )
