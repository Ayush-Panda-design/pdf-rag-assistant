"""Turn a PDF into a book built into the app (src/app/library/<slug>), using the embedding model
from the settings. Run again after changing the PDF, the chunk settings or EMBEDDING_PROVIDER:

  uv run python scripts/build_library.py "manual.pdf" --slug odisha-education-manual \\
      --name "The Odisha Education Manual with Code" --topic "Recognition of private schools"

The book's text goes into the repository: check that whoever can read the repository may read it.
"""

import argparse
from pathlib import Path

from app.container import build_embedder
from app.core.config import get_settings
from app.rag.chunker import SectionChunker
from app.rag.cleaner import clean_pages
from app.rag.library import LIBRARY_DIR, write_book
from app.rag.pdf_loader import PyMuPdfLoader


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a PDF into the app.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--slug", required=True, help="folder name; keep it when rebuilding")
    parser.add_argument("--name", required=True, help="the name people see")
    parser.add_argument("--topic", action="append", default=[], help="a starter question's topic")
    args = parser.parse_args()

    settings = get_settings()
    loader = PyMuPdfLoader(
        max_pages=settings.admin_max_pdf_pages, min_extracted_chars=settings.min_extracted_chars
    )
    pages = clean_pages(loader.load(args.pdf))
    chunks = SectionChunker(
        chunk_size=settings.chunk_size_chars, overlap=settings.chunk_overlap_chars
    ).chunk(pages, title=args.name)
    print(f"{len(pages)} pages, {len(chunks)} chunks; embedding...", flush=True)
    embedder = build_embedder(settings)
    book = write_book(
        LIBRARY_DIR,
        slug=args.slug,
        filename=args.name,
        pages=pages,
        chunks=chunks,
        vectors=embedder.embed_documents([c.indexed_text for c in chunks]),
        embedding_model=embedder.model_name,
        topics=args.topic,
    )
    size = sum(f.stat().st_size for f in book.folder.iterdir()) / 1e6
    print(f"wrote {book.folder} ({size:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
