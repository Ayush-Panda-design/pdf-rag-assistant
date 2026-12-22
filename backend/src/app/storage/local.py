"""Local-disk FileStorage. Keys are opaque and always resolve inside the base directory.

Only for one host: an API and a worker on different machines must share an object store.
"""

import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from app.storage.ports import StoredObject, check_key, owner_folder


class LocalFileStorage:
    def __init__(self, base_dir: Path) -> None:
        self._base = base_dir.resolve()
        self._base.mkdir(parents=True, exist_ok=True)

    def save(self, *, owner_id: str, document_id: str, stream: BinaryIO) -> str:
        key = f"{owner_folder(owner_id)}/{document_id}.pdf"
        target = self.local_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(stream, out, length=1024 * 1024)
        return key

    def local_path(self, key: str) -> Path:
        path = (self._base / check_key(key)).resolve()
        if not path.is_relative_to(self._base):
            raise ValueError("Storage key escapes the storage directory.")
        return path

    @contextmanager
    def open_local(self, key: str) -> Iterator[Path]:
        path = self.local_path(key)
        if not path.exists():
            raise FileNotFoundError(key)
        yield path

    def delete(self, key: str) -> None:
        self.local_path(key).unlink(missing_ok=True)

    def list_keys(self, prefix: str = "") -> Iterator[StoredObject]:
        for path in sorted(self._base.rglob("*")):
            if not path.is_file():
                continue
            key = path.relative_to(self._base).as_posix()
            if key.startswith(prefix):
                modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
                yield StoredObject(key=key, modified=modified)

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
