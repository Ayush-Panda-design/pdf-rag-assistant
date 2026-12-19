"""File storage contract. Local disk today; an S3-style implementation plugs in here later."""

from pathlib import Path
from typing import BinaryIO, Protocol


class FileStorage(Protocol):
    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        """Persist the stream and return an opaque storage key."""
        ...

    def local_path(self, key: str) -> Path: ...

    def delete(self, key: str) -> None: ...
