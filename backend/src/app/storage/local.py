"""Local-disk FileStorage. Keys are opaque and always resolve inside the base directory."""

import hashlib
import shutil
from pathlib import Path
from typing import BinaryIO


class LocalFileStorage:
    def __init__(self, base_dir: Path) -> None:
        self._base = base_dir.resolve()
        self._base.mkdir(parents=True, exist_ok=True)

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        owner_dir = hashlib.sha256(owner_id.encode()).hexdigest()[:16]
        key = f"{owner_dir}/{document_id}.pdf"
        target = self.local_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(stream, out)
        return key

    def local_path(self, key: str) -> Path:
        path = (self._base / key).resolve()
        if not path.is_relative_to(self._base):
            raise ValueError("Storage key escapes the storage directory.")
        return path

    def delete(self, key: str) -> None:
        self.local_path(key).unlink(missing_ok=True)

    def write_bytes(self, key: str, data: bytes) -> None:
        target = self.local_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        # No write-then-rename needed: a checkpoint is read only after its step is marked done in
        # the database, which happens after this write returns, so a half-written file is never
        # read; the step runs again and overwrites it.
        target.write_bytes(data)

    def read_bytes(self, key: str) -> bytes:
        return self.local_path(key).read_bytes()

    def delete_prefix(self, prefix: str) -> None:
        if not prefix.endswith("/"):
            raise ValueError("A prefix must name a folder and end with '/'.")
        folder = self.local_path(prefix.rstrip("/"))
        if folder == self._base:
            raise ValueError("Refusing to delete the whole storage directory.")
        shutil.rmtree(folder, ignore_errors=True)
