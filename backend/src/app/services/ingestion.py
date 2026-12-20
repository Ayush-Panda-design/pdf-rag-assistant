"""Turns a stored PDF into embedded chunks. Safe to re-run: chunk replacement is idempotent."""

import logging
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    NoExtractableText,
    NotFoundError,
    ProviderBusy,
    ProviderError,
    ProviderTimeout,
)
from app.core.timing import StageTimer
from app.jobs.ports import Job
from app.rag.cleaner import clean_pages
from app.rag.ports import Chunker, Embedder, PdfLoader
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.jobs import PostgresJobQueue
from app.storage.ports import FileStorage

logger = logging.getLogger("app.ingestion")

_TRANSIENT = (ProviderBusy, ProviderTimeout, ProviderError)


class IngestionProcessor:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        storage: FileStorage,
        loader: PdfLoader,
        chunker: Chunker,
        embedder: Embedder,
        max_attempts: int,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._loader = loader
        self._chunker = chunker
        self._embedder = embedder
        self._max_attempts = max_attempts

    def process(self, job: Job) -> None:
        try:
            self._run(job)
        except _TRANSIENT as exc:
            if job.attempts < self._max_attempts:
                self._release(job, exc.message)
            else:
                self._fail(job, exc.message)
        except AppError as exc:
            self._fail(job, exc.message)
        except Exception:
            logger.exception("ingestion_unexpected_error", extra={"ctx": {"job_id": job.job_id}})
            self._fail(job, "Unexpected processing error.")

    def _run(self, job: Job) -> None:
        timer = StageTimer()
        document_id = uuid.UUID(job.document_id)
        with self._session_factory() as session:
            document = DocumentRepository(session).get(
                owner_id=job.owner_id, document_id=document_id
            )
            storage_key, title = document.storage_key, Path(document.filename).stem
        if storage_key is None:
            raise NoExtractableText("The document has no stored file.")

        with timer.stage("extraction"):
            pages = clean_pages(self._loader.load(self._storage.local_path(storage_key)))
        with timer.stage("chunking"):
            chunks = self._chunker.chunk(pages, title=title)
        if not chunks:
            raise NoExtractableText()
        with timer.stage("embedding"):
            vectors = self._embedder.embed_documents([c.indexed_text for c in chunks])

        with self._session_factory() as session:
            with timer.stage("db_insert"):
                ChunkRepository(session).replace_for_document(
                    owner_id=job.owner_id,
                    document_id=document_id,
                    chunks=chunks,
                    embeddings=vectors,
                )
                DocumentRepository(session).mark_ready(
                    owner_id=job.owner_id,
                    document_id=document_id,
                    page_count=len(pages),
                    embedding_model=self._embedder.model_name,
                    embedding_dim=self._embedder.dimension,
                )
            PostgresJobQueue(session).mark_done(job.job_id, timings=timer.timings_ms)
            session.commit()
        logger.info(
            "ingestion_done",
            extra={
                "ctx": {
                    "job_id": job.job_id,
                    "document_id": job.document_id,
                    "chunks": len(chunks),
                    "timings_ms": timer.timings_ms,
                }
            },
        )

    def _release(self, job: Job, error: str) -> None:
        with self._session_factory() as session:
            PostgresJobQueue(session).release(job.job_id, error)
            session.commit()
        logger.warning("ingestion_retry", extra={"ctx": {"job_id": job.job_id, "error": error}})

    def _fail(self, job: Job, error: str) -> None:
        with self._session_factory() as session:
            PostgresJobQueue(session).mark_failed(job.job_id, error)
            try:
                DocumentRepository(session).mark_failed(
                    owner_id=job.owner_id, document_id=uuid.UUID(job.document_id), error=error
                )
            except NotFoundError:
                pass  # the user deleted the document while it was being processed
            session.commit()
        logger.error("ingestion_failed", extra={"ctx": {"job_id": job.job_id, "error": error}})
