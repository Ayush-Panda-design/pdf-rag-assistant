"""PyMuPDF-backed PdfLoader. Raises typed errors for unusable files."""

from pathlib import Path
from typing import Any

import pymupdf

from app.core.errors import EncryptedPdf, InvalidPdf, NoExtractableText, TooManyPages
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


class PyMuPdfLoader:
    def __init__(self, *, max_pages: int, min_extracted_chars: int) -> None:
        self._max_pages = max_pages
        self._min_chars = min_extracted_chars

    def load(self, path: Path) -> list[ExtractedPage]:
        try:
            # PyMuPDF's type information is partial; treat the document as Any at this boundary.
            document: Any = pymupdf.open(path)
        except Exception as exc:
            raise InvalidPdf() from exc

        with document:
            if not document.is_pdf:
                raise InvalidPdf()
            if document.needs_pass or document.is_encrypted:
                raise EncryptedPdf()
            if document.page_count == 0:
                raise InvalidPdf("The PDF has no pages.")
            if document.page_count > self._max_pages:
                raise TooManyPages(f"The PDF has more than {self._max_pages} pages.")

            pages: list[ExtractedPage] = []
            try:
                for index, page in enumerate(document, start=1):
                    blocks = page.get_text("blocks", sort=True)
                    texts = [
                        _join_lines(str(block[4])) for block in blocks if block[6] == 0
                    ]  # block[6] == 0 means a text block (not an image)
                    pages.append(ExtractedPage(index, "\n\n".join(text for text in texts if text)))
            except Exception as exc:
                raise InvalidPdf("The PDF could not be read.") from exc

        if sum(len(page.text.strip()) for page in pages) < self._min_chars:
            raise NoExtractableText()
        return pages
