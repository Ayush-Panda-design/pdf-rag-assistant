"""PyMuPDF-backed PdfLoader. Raises typed errors for unusable files."""

from pathlib import Path
from typing import Any

import pymupdf

from app.core.errors import EncryptedPdf, InvalidPdf, NoExtractableText, TooManyPages
from app.rag.page_layout import read_facing_pages
from app.rag.ports import ExtractedPage


def _join_lines(block_text: str) -> str:
    """Re-join soft-wrapped lines inside one text block, repairing hyphenated line breaks."""
    lines = [line.strip() for line in block_text.splitlines() if line.strip()]
    joined = ""
    for line in lines:
        if not joined:
            joined = line
        elif joined.endswith("-") and line[:1].islower():
            joined = joined[:-1] + line
        else:
            joined = f"{joined} {line}"
    return joined


# Upload checks read at most this many pages, spread through the file, to find text quickly.
_SAMPLE_PAGES = 40


def _page_text(page: Any) -> str:
    blocks = page.get_text("blocks", sort=True)
    texts = [_join_lines(str(block[4])) for block in blocks if block[6] == 0]  # 0 = text block
    return "\n\n".join(text for text in texts if text)


def _open(path: Path, max_pages: int) -> Any:
    try:
        # PyMuPDF's type information is partial; treat the document as Any at this boundary.
        document: Any = pymupdf.open(path)
    except Exception as exc:
        raise InvalidPdf() from exc
    try:
        if not document.is_pdf:
            raise InvalidPdf()
        if document.needs_pass or document.is_encrypted:
            raise EncryptedPdf()
        if document.page_count == 0:
            raise InvalidPdf("The PDF has no pages.")
        if document.page_count > max_pages:
            raise TooManyPages(f"The PDF has more than {max_pages} pages.")
    except Exception:
        document.close()
        raise
    return document


class PyMuPdfLoader:
    """max_pages is the ceiling for any document; uploads may set a lower one per person."""

    def __init__(self, *, max_pages: int, min_extracted_chars: int) -> None:
        self._max_pages = max_pages
        self._min_chars = min_extracted_chars

    def inspect(self, path: Path, *, max_pages: int) -> int:
        with _open(path, min(max_pages, self._max_pages)) as document:
            count = int(document.page_count)
            step = max(1, count // _SAMPLE_PAGES)
            found = 0
            try:
                for index in range(0, count, step):
                    found += len(_page_text(document[index]).strip())
                    if found >= self._min_chars:
                        return count
            except Exception as exc:
                raise InvalidPdf("The PDF could not be read.") from exc
        # The sample had too little text: check every page before refusing the file.
        self.load(path)
        return count

    def load(self, path: Path) -> list[ExtractedPage]:
        with _open(path, self._max_pages) as document:
            try:
                facing = read_facing_pages(document) or [None] * document.page_count
                pages = [
                    ExtractedPage(index, _page_text(page) if text is None else text)
                    for index, (page, text) in enumerate(zip(document, facing, strict=True), 1)
                ]
            except Exception as exc:
                raise InvalidPdf("The PDF could not be read.") from exc

        if sum(len(page.text.strip()) for page in pages) < self._min_chars:
            raise NoExtractableText()
        return pages
