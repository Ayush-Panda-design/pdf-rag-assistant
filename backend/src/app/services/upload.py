"""Accepts a PDF upload: validates it, stores it, and queues ingestion."""

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import FileTooLarge, InvalidPdf, QueueFull, StorageUnavailable
from app.jobs.ports import JobQueue
from app.rag.ports import PdfInspector
from app.repositories.documents import DocumentRepository
from app.schemas.documents import UploadResponse
from app.storage.ports import FileStorage

logger = logging.getLogger("app.upload")

_CHUNK = 1024 * 1024
_UNSAFE = re.compile(r"[^\w .()\-]")


def safe_filename(name: str | None) -> str:
    base = Path((name or "").replace("\\", "/")).name
    cleaned = _UNSAFE.sub("_", base).strip(" .")[:200]
    return cleaned or "document.pdf"


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int
    max_pages: int
    max_queued_jobs: int | None = None  # above this many waiting jobs, refuse with a retry time


class UploadService:
    def __init__(
        self,
        *,
        session: Session,
        storage: FileStorage,
        inspector: PdfInspector,
        queue: JobQueue,
        limits: UploadLimits,
    ) -> None:
        self._session = session
        self._documents = DocumentRepository(session)
        self._storage = storage
        self._inspector = inspector
        self._queue = queue
        self._limits = limits

    def upload(
        self,
        *,
        owner_id: str,
        filename: str | None,
        stream: BinaryIO,
        admit: Callable[[], None] | None = None,
    ) -> UploadResponse:
        """Store a PDF. `admit` runs only when a new document would be made, never for a repeat."""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "upload.pdf"
            sha256 = self._receive(stream, path)
            # Opens it, refuses encryption and too many pages, and finds text, without extracting
            # every page: a 500-page manual is extracted by the worker, not inside this request.
            page_count = self._inspector.inspect(path, max_pages=self._limits.max_pages)
            name = safe_filename(filename)

            existing = self._documents.find_by_sha256(owner_id=owner_id, sha256=sha256)
            if existing is not None and existing.status != "failed":
                return UploadResponse.model_validate(existing).model_copy(
                    update={"duplicate": True}
                )

            self._check_queue()
            if admit is not None:
                admit()
            key: str | None = None
            try:
                if existing is not None:  # a previous attempt failed: reuse the row and retry
                    document_id = existing.id
                    self._documents.reset_for_retry(owner_id=owner_id, document_id=document_id)
                else:
                    document_id = self._documents.add(
                        owner_id=owner_id, filename=name, sha256=sha256
                    ).id
                with path.open("rb") as saved:
                    key = self._storage.save(
                        owner_id=owner_id, document_id=str(document_id), stream=saved
                    )
                self._documents.attach_file(
                    owner_id=owner_id,
                    document_id=document_id,
                    storage_key=key,
                    page_count=page_count,
                )
                job_id = self._queue.enqueue(document_id=str(document_id), kind="ingest")
                self._session.commit()
            except IntegrityError:
                # Two identical uploads raced; the other one won, so return its document.
                self._session.rollback()
                self._discard(key)
                winner = self._documents.find_by_sha256(owner_id=owner_id, sha256=sha256)
                if winner is None:
                    raise
                return UploadResponse.model_validate(winner).model_copy(update={"duplicate": True})
            except BaseException:
                # The file was stored but the records were not: remove it now, or the
                # reconciliation sweep will. (A failed store raises before key is set.)
                self._session.rollback()
                self._discard(key)
                raise

            document = self._documents.get(owner_id=owner_id, document_id=document_id)
            return UploadResponse.model_validate(document).model_copy(
                update={"queued_ahead": self._queue.queued_ahead(job_id)}
            )

    def _discard(self, key: str | None) -> None:
        if key is None:
            return
        try:
            self._storage.delete(key)
        except (OSError, StorageUnavailable):
            logger.warning("upload_file_not_removed", extra={"ctx": {"key": key}})

    def _check_queue(self) -> None:
        """Refuse before storing anything when the queue is full: the person keeps the file and
        is told when to try again, rather than it waiting an unknown time."""
        cap = self._limits.max_queued_jobs
        if cap is None or self._queue.queued_count() < cap:
            return
        raise QueueFull(retry_after_seconds=300)

    def _receive(self, stream: BinaryIO, path: Path) -> str:
        """Copy the stream to disk, enforcing the size cap and PDF magic bytes while hashing."""
        digest = hashlib.sha256()
        total = 0
        with path.open("wb") as out:
            first = True
            while chunk := stream.read(_CHUNK):
                if first:
                    if not chunk.startswith(b"%PDF-"):
                        raise InvalidPdf()
                    first = False
                total += len(chunk)
                if total > self._limits.max_bytes:
                    raise FileTooLarge()
                digest.update(chunk)
                out.write(chunk)
            if first:  # empty upload
                raise InvalidPdf("The uploaded file is empty.")
        return digest.hexdigest()
