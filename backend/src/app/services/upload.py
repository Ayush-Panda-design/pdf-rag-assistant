"""Accepts a PDF upload: validates it, stores it, and queues ingestion."""

import hashlib
import re
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import FileTooLarge, InvalidPdf
from app.jobs.ports import JobQueue
from app.rag.ports import PdfLoader
from app.repositories.documents import DocumentRepository
from app.schemas.documents import UploadResponse
from app.storage.ports import FileStorage

_CHUNK = 1024 * 1024
_UNSAFE = re.compile(r"[^\w .()\-]")


def safe_filename(name: str | None) -> str:
    base = Path((name or "").replace("\\", "/")).name
    cleaned = _UNSAFE.sub("_", base).strip(" .")[:200]
    return cleaned or "document.pdf"


class UploadService:
    def __init__(
        self,
        *,
        session: Session,
        storage: FileStorage,
        loader: PdfLoader,
        queue: JobQueue,
        max_upload_bytes: int,
    ) -> None:
        self._session = session
        self._documents = DocumentRepository(session)
        self._storage = storage
        self._loader = loader
        self._queue = queue
        self._max_bytes = max_upload_bytes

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
            page_count = len(self._loader.load(path))  # validates: opens, not encrypted, has text
            name = safe_filename(filename)

            existing = self._documents.find_by_sha256(owner_id=owner_id, sha256=sha256)
            if existing is not None and existing.status != "failed":
                return UploadResponse.model_validate(existing).model_copy(
                    update={"duplicate": True}
                )

            if admit is not None:
                admit()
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
                self._queue.enqueue(document_id=str(document_id), kind="ingest")
                self._session.commit()
            except IntegrityError:
                # Two identical uploads raced; the other one won, so return its document.
                self._session.rollback()
                winner = self._documents.find_by_sha256(owner_id=owner_id, sha256=sha256)
                if winner is None:
                    raise
                return UploadResponse.model_validate(winner).model_copy(update={"duplicate": True})

            document = self._documents.get(owner_id=owner_id, document_id=document_id)
            return UploadResponse.model_validate(document)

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
                if total > self._max_bytes:
                    raise FileTooLarge()
                digest.update(chunk)
                out.write(chunk)
            if first:  # empty upload
                raise InvalidPdf("The uploaded file is empty.")
        return digest.hexdigest()
