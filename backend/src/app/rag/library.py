"""Books built into the app: read, split and embedded once, and shipped with the code, so nobody
uploads them and starting up needs no AI call.

Each book is a folder with
  manifest.json   what it is, which embedding model made its vectors, and checksums
  pages.json.gz   [[page number, text], ...]
  chunks.json.gz  [[index, first page, last page, section, heading line, text], ...]
  vectors.bin     one vector per chunk, as little-endian half-precision numbers

scripts/build_library.py writes them. Half precision keeps the file at half the size; the
rounding is far below the differences that decide a search ranking."""

import gzip
import hashlib
import json
import re
import struct
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.rag.ports import Chunk, ExtractedPage

LIBRARY_DIR = Path(__file__).resolve().parents[1] / "library"
_NAMESPACE = uuid.UUID("5d0f6d1c-3a55-4c39-9e0c-7b2a9a7f1f10")
_FILES = ("pages.json.gz", "chunks.json.gz", "vectors.bin")


class LibraryDamaged(Exception):
    """A book's files do not match its manifest."""


@dataclass(frozen=True)
class LibraryBook:
    folder: Path
    slug: str
    filename: str  # the name people see
    page_count: int
    chunk_count: int
    embedding_model: str
    embedding_dim: int
    topics: tuple[str, ...]  # starter questions, chosen by hand: scanned headings are unreadable
    checksums: dict[str, str]

    @property
    def document_id(self) -> uuid.UUID:
        """The same in every database and after every rebuild, so saved chats keep their book."""
        return uuid.uuid5(_NAMESPACE, self.slug)

    @property
    def digest(self) -> str:
        """Changes when the content that belongs in the database changes."""
        content = [self.embedding_model, self.embedding_dim, *sorted(self.checksums.items())]
        return hashlib.sha256(json.dumps(content).encode()).hexdigest()

    def pages(self) -> list[tuple[int, str]]:
        return [(number, text) for number, text in json.loads(gzip.decompress(self._read(0)))]

    def chunks(self) -> Iterator[tuple[Chunk, list[float]]]:
        rows = json.loads(gzip.decompress(self._read(1)))
        vectors = self._read(2)
        vector = struct.Struct(f"<{self.embedding_dim}e")
        if not len(rows) == self.chunk_count == len(vectors) / vector.size:
            raise LibraryDamaged(self.slug)
        for row, values in zip(rows, vector.iter_unpack(vectors), strict=True):
            index, first, last, section, heading, text = row
            yield Chunk(index, first, last, section, text, heading + text), list(values)

    def sections(self) -> dict[str, tuple[int, str]]:
        """The first page and passage of every section, without unpacking the vectors."""
        first: dict[str, tuple[int, str]] = {}
        for _, page, _, section, _, text in json.loads(gzip.decompress(self._read(1))):
            if section:
                first.setdefault(section, (page, text))
        return first

    def passages(self) -> dict[str, range]:
        """The indexes of every law's passages; a law stands in one piece in the book."""
        spans: dict[str, range] = {}
        for index, _, _, law, _, _ in json.loads(gzip.decompress(self._read(1))):
            if law:
                spans[law] = range(spans[law].start if law in spans else index, index + 1)
        return spans

    def provisions(self) -> dict[tuple[str, str], range]:
        """Where each section of an Act stands: (law, "6-A") to the indexes of its passages. Read
        from the headings, so a section whose heading the scan lost is not in it."""
        starts: dict[str, list[tuple[str, int]]] = {}
        ends: dict[str, int] = {}
        for index, _, _, law, _, text in json.loads(gzip.decompress(self._read(1))):
            if not law or not _AN_ACT.search(law):
                continue
            ends[law] = index + 1
            found = starts.setdefault(law, [])
            for match in _SECTION_HEADING.finditer(text):
                number, title = re.sub(r"\s", "", match[1]), match[2]
                if number == "1" and title.startswith("Short"):
                    found.clear()  # what came before is the statement of objects, not the Act
                before = _order(found[-1][0]) if found else (0, "")
                if before < _order(number) and _order(number)[0] <= before[0] + _MOST_LOST:
                    found.append((number, index))
        spans: dict[tuple[str, str], range] = {}
        for law, found in starts.items():
            stops = [*(start for _, start in found[1:]), ends[law]]
            for (number, start), stop in zip(found, stops, strict=False):
                spans[law, number] = range(start, max(stop, start + 1))
        return spans

    def _read(self, which: int) -> bytes:
        name = _FILES[which]
        data = (self.folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != self.checksums[name]:
            raise LibraryDamaged(f"{self.slug}/{name}")
        return data


_MOST_LOST = 5  # headings lost in a row to the scan; a bigger jump is some other number
_AN_ACT = re.compile(r"\bAct\b")
# "6-A. Condition for recognition", but not the footnote "6. Substituted by Odisha Act No. 13".
_SECTION_HEADING = re.compile(
    r"^\W{0,3}(?:\d{0,2}\[)?(\d{1,3}(?:\s?-\s?[A-Z])?)[.,]\s*[\[(]?\s*"
    r"((?!Substituted|Inserted|Added|Omitted|Deleted|Renumbered|Amended)[A-Z]\w+)",
    re.MULTILINE,
)


def _order(number: str) -> tuple[int, str]:
    digits, _, letter = number.partition("-")
    return int(digits), letter


class BookPages:
    """The whole pages of the built-in books, unpacked the first time one is looked at."""

    def __init__(self, books: Sequence[LibraryBook]) -> None:
        self._books = {book.document_id: book for book in books}
        self._pages: dict[uuid.UUID, dict[int, str]] = {}

    def text(self, document_id: uuid.UUID, page: int) -> str | None:
        if document_id not in self._books:
            return None
        if document_id not in self._pages:
            self._pages[document_id] = dict(self._books[document_id].pages())
        return self._pages[document_id].get(page)


def read_library(root: Path = LIBRARY_DIR) -> list[LibraryBook]:
    return [_read_manifest(path) for path in sorted(root.glob("*/manifest.json"))]


def _read_manifest(path: Path) -> LibraryBook:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return LibraryBook(folder=path.parent, **{**data, "topics": tuple(data["topics"])})


def write_book(
    root: Path,
    *,
    slug: str,
    filename: str,
    pages: Sequence[ExtractedPage],
    chunks: Sequence[Chunk],
    vectors: Sequence[Sequence[float]],
    embedding_model: str,
    topics: Sequence[str],
) -> LibraryBook:
    if not chunks or len(chunks) != len(vectors):
        raise ValueError("a book needs one vector for each chunk")
    dimension = len(vectors[0])
    rows = []
    for c in chunks:
        heading = c.indexed_text.removesuffix(c.raw_text)
        if heading + c.raw_text != c.indexed_text:
            raise ValueError("a chunk's indexed text must end with its own text")
        rows.append([c.chunk_index, c.page_start, c.page_end, c.section, heading, c.raw_text])
    contents = (
        _compress([[p.page_number, p.text] for p in pages]),
        _compress(rows),
        b"".join(struct.pack(f"<{dimension}e", *v) for v in vectors),
    )
    folder = root / slug
    folder.mkdir(parents=True, exist_ok=True)
    checksums = {}
    for name, data in zip(_FILES, contents, strict=True):
        (folder / name).write_bytes(data)
        checksums[name] = hashlib.sha256(data).hexdigest()
    manifest = {
        "slug": slug,
        "filename": filename,
        "page_count": len(pages),
        "chunk_count": len(chunks),
        "embedding_model": embedding_model,
        "embedding_dim": dimension,
        "topics": list(topics),
        "checksums": checksums,
    }
    path = folder / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return _read_manifest(path)


def _compress(value: object) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return gzip.compress(raw, mtime=0)  # no timestamp: the same book gives the same file
