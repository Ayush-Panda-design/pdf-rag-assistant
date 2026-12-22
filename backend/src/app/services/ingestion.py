"""Turns a stored PDF into embedded chunks.

The work runs as checkpointed steps (extract, chunk, embed): a job retried after a provider
failure, or resumed after a crash, reuses the output of every step that finished. The final
transaction stores the chunks, marks the document ready and emits a `document_ready` event
together. Safe to re-run: chunk replacement is idempotent.

A long document is embedded in parts, each saved as it finishes, because a free AI quota can
stretch it over hours or days. When the daily quota runs out the job pauses and later carries on
from the last saved part.
"""

import base64
import hashlib
import json
import logging
import uuid
from array import array
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import asdict
from functools import partial
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    NoExtractableText,
    NotFoundError,
    ProviderBusy,
    ProviderError,
    ProviderQuotaExhausted,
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


def _encode_part(vectors: list[list[float]], *, made_from: str) -> bytes:
    # Single precision, as pgvector stores them: a rulebook's parts would be 70 MB as text.
    packed = [base64.b64encode(array("f", v).tobytes()).decode("ascii") for v in vectors]
    return _dump({"made_from": made_from, "vectors": packed})


def _decode_part(data: bytes, *, made_from: str) -> list[list[float]]:
    saved = json.loads(data)
    if saved["made_from"] != made_from:
        raise ValueError("The saved part is from other text or another embedding model.")
    return [array("f", base64.b64decode(v)).tolist() for v in saved["vectors"]]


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
        embed_part_size: int = 30,
        quota_pause_seconds: int = 3600,
        quota_give_up_seconds: int = 14 * 86400,
    ) -> None:
        self._embed_part_size = embed_part_size
        self._quota_pause = quota_pause_seconds
        self._quota_give_up = quota_give_up_seconds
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
        except ProviderQuotaExhausted as exc:
            self._pause(job, exc)
        except _TRANSIENT as exc:
            if self._tries(job) < self._max_attempts:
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
        texts = [c.indexed_text for c in chunks]
        if len(texts) <= self._embed_part_size:
            vectors = runner.run(
                steps.EMBED,
                lambda: self._embedder.embed_documents(texts),
                encode=_encode_vectors,
                decode=_decode_vectors,
                timing=timing,
            )
        else:
            with timing(steps.EMBED):
                vectors = self._embed_in_parts(job, runner, texts)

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
                    "resumed_steps": len(runner.skipped),
                    "timings_ms": timer.timings_ms,
                }
            },
        )

    def _embed_in_parts(
        self, job: Job, runner: StepRunner, texts: Sequence[str]
    ) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._embed_part_size):
            part = texts[start : start + self._embed_part_size]
            made_from = hashlib.sha256(
                _dump([self._embedder.model_name, self._embedder.dimension, *part])
            ).hexdigest()
            already_saved = len(runner.skipped)
            vectors.extend(
                runner.run(
                    steps.embed_part(start),
                    partial(self._embedder.embed_documents, part),
                    encode=partial(_encode_part, made_from=made_from),
                    decode=partial(_decode_part, made_from=made_from),
                )
            )
            if len(runner.skipped) == already_saved:
                with self._session_factory() as session:
                    PostgresJobQueue(session).record_progress(
                        job.job_id, attempt=job.attempts, done=len(vectors), total=len(texts)
                    )
                    session.commit()
                logger.info(
                    "ingestion_progress",
                    extra={
                        "ctx": {
                            "job_id": job.job_id,
                            "chunks_done": len(vectors),
                            "chunks_total": len(texts),
                            "percent": len(vectors) * 100 // len(texts),
                        }
                    },
                )
        return vectors

    def _tries(self, job: Job) -> int:
        """Tries since the job last saved some work, so a long one is not given up on while it
        is still moving."""
        with self._session_factory() as session:
            return PostgresJobQueue(session).failed_tries(job.job_id)

    def _pause(self, job: Job, exc: ProviderQuotaExhausted) -> None:
        with self._session_factory() as session:
            queue = PostgresJobQueue(session)
            waited = queue.seconds_without_progress(job.job_id)
            if waited < self._quota_give_up:
                queue.pause(
                    job.job_id, exc.message, attempt=job.attempts, seconds=self._quota_pause
                )
                session.commit()
        if waited >= self._quota_give_up:
            self._fail(job, exc.message, reason=exc.reason)
            return
        logger.warning(
            "ingestion_paused",
            extra={
                "ctx": {
                    "job_id": job.job_id,
                    "resume_in_seconds": self._quota_pause,
                    "reason": exc.reason,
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
