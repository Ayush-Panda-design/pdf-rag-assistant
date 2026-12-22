"""File storage contract: local disk for development and single-host deploys, any S3-compatible
object store (AWS S3, Cloudflare R2, Backblaze B2, MinIO) when the API and worker run apart."""

import hashlib
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Protocol


@dataclass(frozen=True)
class StoredObject:
    key: str
    modified: datetime  # timezone-aware


class FileStorage(Protocol):
    """Every operation is safe to repeat. A missing key raises FileNotFoundError where the
    content is needed; a store that refuses or does not answer raises StorageUnavailable."""

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        """Persist the stream (read in pieces, never whole into memory) and return its key."""
        ...

    def open_local(self, key: str) -> AbstractContextManager[Path]:
        """A local file with the stored content, for readers that need a path (the PDF loader).
        For an object store it is a temporary download, removed when the context ends."""
        ...

    def delete(self, key: str) -> None:
        """Delete the object. Deleting a key that does not exist is not an error."""
        ...

    def list_keys(self, prefix: str = "") -> Iterator[StoredObject]:
        """Every stored object under prefix, for reconciliation with the database."""
        ...

    def write_bytes(self, key: str, data: bytes) -> None:
        """Write data under a caller-chosen key, replacing what was there (job checkpoints)."""
        ...

    def read_bytes(self, key: str) -> bytes:
        """Raise FileNotFoundError when nothing is stored under the key."""
        ...

    def delete_prefix(self, prefix: str) -> None:
        """Delete everything stored under keys starting with prefix (a folder-like "a/b/")."""
        ...


@dataclass(frozen=True)
class StorageCheck:
    """What `python -m app.cli storage check` and the production start-up check report."""

    read_write: bool
    publicly_readable: bool | None  # None: the store did not give an answer either way
    # Days a deleted or overwritten object stays recoverable (GCS soft delete); None when the
    # store has no such setting or it could not be read.
    soft_delete_days: float | None = None

    @property
    def ok(self) -> bool:
        return self.read_write and self.publicly_readable is False


class CheckableStorage(Protocol):
    """A cloud store that can check its own access and privacy."""

    def check(self) -> StorageCheck: ...


def check_key(key: str) -> str:
    """Refuse keys that could escape the storage area or collide with folder semantics."""
    parts = key.split("/")
    if not key or key.startswith("/") or "\\" in key or any(p in ("", ".", "..") for p in parts):
        raise ValueError("Storage key escapes the storage area or is malformed.")
    return key


def owner_folder(owner_id: str) -> str:
    """Owners' files are grouped under a hash of their id, so the id itself never appears."""
    return hashlib.sha256(owner_id.encode()).hexdigest()[:16]
