"""Turn a PDF into a book built into the app (src/app/library/<slug>), using the embedding model
from the settings. Run again after changing the PDF, the chunk settings or EMBEDDING_PROVIDER:

  uv run python scripts/build_library.py "manual.pdf" --slug odisha-education-manual \\
      --name "The Odisha Education Manual with Code" --topic "Recognition of private schools" \\
      --outline scripts/odisha-education-manual.outline.json

The outline names the laws in the book and where each starts. The build stops if one is not found.
The book's text goes into the repository: check that whoever can read the repository may read it.
"""

import argparse
from pathlib import Path

from app.container import build_embedder
from app.core.config import get_settings
from app.rag.chunker import SectionChunker
from app.rag.cleaner import clean_pages
from app.rag.library import LIBRARY_DIR, write_book
from app.rag.outline import chunk_by_outline, read_outline
from app.rag.pdf_loader import PyMuPdfLoader

_PROGRESS_EVERY = 300  # chunks


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a PDF into the app.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--slug", required=True, help="folder name; keep it when rebuilding")
    parser.add_argument("--name", required=True, help="the name people see")
    parser.add_argument("--topic", action="append", default=[], help="a starter question's topic")
    parser.add_argument("--outline", type=Path, help="JSON list of the parts: page, starts, title")
    args = parser.parse_args()

    settings = get_settings()
    loader = PyMuPdfLoader(
        max_pages=settings.admin_max_pdf_pages, min_extracted_chars=settings.min_extracted_chars
    )
    pages = clean_pages(loader.load(args.pdf))
    chunker = SectionChunker(
        chunk_size=settings.chunk_size_chars, overlap=settings.chunk_overlap_chars
    )
    chunks = (
        chunk_by_outline(chunker, pages, read_outline(args.outline))
        if args.outline
        else chunker.chunk(pages, title=args.name)
    )
    print(f"{len(pages)} pages, {len(chunks)} chunks; embedding...", flush=True)
    embedder = build_embedder(settings)
    texts = [c.indexed_text for c in chunks]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), _PROGRESS_EVERY):
        vectors += embedder.embed_documents(texts[start : start + _PROGRESS_EVERY])
        print(f"  {len(vectors)} of {len(texts)}", flush=True)
    book = write_book(
        LIBRARY_DIR,
        slug=args.slug,
        filename=args.name,
        pages=pages,
        chunks=chunks,
        vectors=vectors,
        embedding_model=embedder.model_name,
        topics=args.topic,
    )
    size = sum(f.stat().st_size for f in book.folder.iterdir()) / 1e6
    print(f"wrote {book.folder} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
