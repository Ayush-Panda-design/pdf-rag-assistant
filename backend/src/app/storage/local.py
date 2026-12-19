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
