"""Turns a stored PDF into embedded chunks.

The work runs as checkpointed steps (extract, chunk, embed): a job retried after a provider
failure, or resumed after a crash, reuses the output of every step that finished. The final
transaction stores the chunks, marks the document ready and emits a `document_ready` event
together. Safe to re-run: chunk replacement is idempotent.
"""

import json
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    NoExtractableText,
    NotFoundError,
    ProviderBusy,
    ProviderError,
    ProviderTimeout,
    StorageUnavailable,
    StoredFileMissing,
)
from app.core.timing import StageTimer
from app.jobs.ports import Job, JobLost
from app.rag.cleaner import clean_pages
from app.rag.ports import Chunk, Chunker, Embedder, ExtractedPage, PdfLoader
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.drafts import DocumentPageRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.outbox import OutboxRepository
from app.services.steps import StepRunner
from app.storage.ports import FileStorage
from app.workflow import steps
from app.workflow.events import DOCUMENT_READY

logger = logging.getLogger("app.ingestion")

_TRANSIENT = (ProviderBusy, ProviderTimeout, ProviderError, StorageUnavailable)

# Stage names in jobs.timings, kept from before the steps were checkpointed.
_TIMING = {steps.EXTRACT: "extraction", steps.CHUNK: "chunking", steps.EMBED: "embedding"}


def _dump(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _encode_pages(pages: list[ExtractedPage]) -> bytes:
    return _dump([asdict(p) for p in pages])


def _decode_pages(data: bytes) -> list[ExtractedPage]:
    return [ExtractedPage(**p) for p in json.loads(data)]


def _encode_chunks(chunks: list[Chunk]) -> bytes:
    return _dump([asdict(c) for c in chunks])


def _decode_chunks(data: bytes) -> list[Chunk]:
    return [Chunk(**c) for c in json.loads(data)]


def _encode_vectors(vectors: list[list[float]]) -> bytes:
    return _dump(vectors)


def _decode_vectors(data: bytes) -> list[list[float]]:
    return [[float(x) for x in v] for v in json.loads(data)]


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
            self._process(job)
        except JobLost:
            # Recovered as stale and claimed again while this worker was still busy (its
            # heartbeats did not get through). The newer attempt owns the job; write nothing.
            logger.warning(
                "job_lost",
                extra={"ctx": {"job_id": job.job_id, "attempt": job.attempts}},
            )

    def _process(self, job: Job) -> None:
        try:
            self._run(job)
        except _TRANSIENT as exc:
            if job.attempts < self._max_attempts:
                self._release(job, exc.message, reason=exc.reason)
            else:
                self._fail(job, exc.message, reason=exc.reason)
        except AppError as exc:
            self._fail(job, exc.message, reason=exc.reason)
        except JobLost:
            raise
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
        key: str = storage_key

        def extract() -> list[ExtractedPage]:
            # Fetched only when this step runs: a resumed job never downloads the PDF again.
            try:
                with self._storage.open_local(key) as pdf_path:
                    return clean_pages(self._loader.load(pdf_path))
            except FileNotFoundError:
                raise StoredFileMissing() from None

        runner = StepRunner(
            session_factory=self._session_factory,
            storage=self._storage,
            job_id=job.job_id,
            attempt=job.attempts,
        )

        def timing(step: str) -> AbstractContextManager[None]:
            return timer.stage(_TIMING[step])

        pages = runner.run(
            steps.EXTRACT,
            extract,
            encode=_encode_pages,
            decode=_decode_pages,
            timing=timing,
        )
        chunks = runner.run(
            steps.CHUNK,
            lambda: self._chunker.chunk(pages, title=title),
            encode=_encode_chunks,
            decode=_decode_chunks,
            timing=timing,
        )
        if not chunks:
            raise NoExtractableText()
        vectors = runner.run(
            steps.EMBED,
            lambda: self._embedder.embed_documents([c.indexed_text for c in chunks]),
            encode=_encode_vectors,
            decode=_decode_vectors,
            timing=timing,
        )

        with self._session_factory() as session:
            # Locks the job row first: a worker that lost the job stops here, before touching
            # the chunks, and recovery cannot take the job while this transaction runs.
            PostgresJobQueue(session).hold(job.job_id, attempt=job.attempts)
            with timer.stage("db_insert"):
                ChunkRepository(session).replace_for_document(
                    owner_id=job.owner_id,
                    document_id=document_id,
                    chunks=chunks,
                    embeddings=vectors,
                )
                # The page text, kept so a draft can quote and check the order word for word.
                DocumentPageRepository(session).replace_for_document(
                    document_id=document_id,
                    pages=[(page.page_number, page.text) for page in pages],
                )
                DocumentRepository(session).mark_ready(
                    owner_id=job.owner_id,
                    document_id=document_id,
                    page_count=len(pages),
                    embedding_model=self._embedder.model_name,
                    embedding_dim=self._embedder.dimension,
                )
            OutboxRepository(session).emit(
                kind=DOCUMENT_READY,
                aggregate_type="document",
                aggregate_id=job.document_id,
                payload={"owner_id": job.owner_id, "chunks": len(chunks)},
            )
            PostgresJobQueue(session).mark_done(
                job.job_id, attempt=job.attempts, timings=timer.timings_ms
            )
            session.commit()
        runner.discard_outputs()
        logger.info(
            "ingestion_done",
            extra={
                "ctx": {
                    "job_id": job.job_id,
                    "document_id": job.document_id,
                    "chunks": len(chunks),
                    "resumed_steps": runner.skipped,
                    "timings_ms": timer.timings_ms,
                }
            },
        )

    def _release(self, job: Job, error: str, *, reason: str | None = None) -> None:
        with self._session_factory() as session:
            PostgresJobQueue(session).release(job.job_id, error, attempt=job.attempts)
            session.commit()
        logger.warning(
            "ingestion_retry",
            extra={"ctx": {"job_id": job.job_id, "error": error, "reason": reason}},
        )

    def _fail(self, job: Job, error: str, *, reason: str | None = None) -> None:
        with self._session_factory() as session:
            PostgresJobQueue(session).mark_failed(job.job_id, error, attempt=job.attempts)
            try:
                DocumentRepository(session).mark_failed(
                    owner_id=job.owner_id, document_id=uuid.UUID(job.document_id), error=error
                )
            except NotFoundError:
                pass  # the user deleted the document while it was being processed
            session.commit()
        # A failed job is final (a new upload makes a new job), so its checkpoints are not needed.
        StepRunner(
            session_factory=self._session_factory,
            storage=self._storage,
            job_id=job.job_id,
            attempt=job.attempts,
        ).discard_outputs()
        logger.error(
            "ingestion_failed",
            extra={"ctx": {"job_id": job.job_id, "error": error, "reason": reason}},
        )
