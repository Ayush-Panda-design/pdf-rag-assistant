"""Retrieval ablation: dense vs full-text vs hybrid vs hybrid without the context prefix.

Usage (from the backend folder, with the database running):
    uv run python -m eval.ablation --synthetic --fake-embedder
    uv run python -m eval.ablation --pdf path/to/policy.pdf --questions eval/questions.jsonl

--fake-embedder uses offline hashed vectors: it checks the plumbing but says nothing about real
embedding quality. Run without it (needs the AI settings in .env) for numbers worth reporting.
"""

import argparse
import dataclasses
import json
import time
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import text

from app.container import build_embedder
from app.core.config import DatabaseSettings, get_settings
from app.db.session import create_db_engine, create_session_factory
from app.rag.chunker import SectionChunker
from app.rag.cleaner import clean_pages
from app.rag.fake_embedder import FakeEmbedder
from app.rag.pdf_loader import PyMuPdfLoader
from app.repositories.chunks import ChunkRepository
from app.repositories.documents import DocumentRepository
from app.repositories.retrieval import PgHybridRetriever
from eval.metrics import (
    mean,
    page_hit,
    percentile,
    recall_at_k,
    reciprocal_rank,
    suggest_similarity_floor,
)
from eval.synthetic import LEAVE_POLICY, make_pdf

VARIANTS = [
    ("dense only", "dense", True),
    ("full-text only", "fulltext", True),
    ("hybrid (RRF)", "hybrid", True),
    ("hybrid, no context prefix", "hybrid", False),
]


def load_questions(path: Path) -> list[dict]:  # type: ignore[type-arg]
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--synthetic", action="store_true", help="use the built-in sample policy")
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--fake-embedder", action="store_true")
    parser.add_argument("--output", type=Path, help="also write the tables to this markdown file")
    args = parser.parse_args()
    if bool(args.pdf) == args.synthetic:
        parser.error("give exactly one of --pdf or --synthetic")
    questions_path = args.questions or Path("eval/questions.synthetic.jsonl")
    questions = load_questions(questions_path)

    if args.fake_embedder:
        db = DatabaseSettings()  # type: ignore[call-arg]
        database_url = db.database_url
        embedder = FakeEmbedder(dimension=db.embedding_dim)
        top_k = 6
        chunk_size, overlap, max_pages, min_chars = 800, 120, 300, 100
    else:
        settings = get_settings()
        database_url = settings.database_url
        embedder = build_embedder(settings)
        top_k = settings.retrieval_top_k
        chunk_size, overlap = settings.chunk_size_chars, settings.chunk_overlap_chars
        max_pages, min_chars = settings.max_pdf_pages, settings.min_extracted_chars

    engine = create_db_engine(database_url)
    session_factory = create_session_factory(engine)
    owner = f"eval-{uuid.uuid4().hex[:8]}"

    with TemporaryDirectory() as tmp:
        pdf_path = args.pdf or make_pdf(LEAVE_POLICY, Path(tmp) / "synthetic-leave-policy.pdf")
        pages = clean_pages(
            PyMuPdfLoader(max_pages=max_pages, min_extracted_chars=min_chars).load(pdf_path)
        )
        chunks = SectionChunker(chunk_size=chunk_size, overlap=overlap).chunk(
            pages, title=pdf_path.stem
        )
    print(
        f"{len(chunks)} chunks from {len(pages)} pages; {len(questions)} questions; top_k={top_k}"
    )

    try:
        with session_factory() as session:
            documents = {}
            for with_prefix in (True, False):
                variant_chunks = (
                    chunks
                    if with_prefix
                    else [dataclasses.replace(c, indexed_text=c.raw_text) for c in chunks]
                )
                doc = DocumentRepository(session).add(
                    owner_id=owner, filename=f"eval-{with_prefix}.pdf", sha256=uuid.uuid4().hex * 2
                )
                vectors = embedder.embed_documents([c.indexed_text for c in variant_chunks])
                ChunkRepository(session).replace_for_document(
                    owner_id=owner, document_id=doc.id, chunks=variant_chunks, embeddings=vectors
                )
                documents[with_prefix] = str(doc.id)
            session.commit()

            retriever = PgHybridRetriever(session, embedder)
            answerable = [q for q in questions if q["type"] == "answerable"]
            rows = []
            for label, mode, with_prefix in VARIANTS:
                r3, r6, pages_hit, rr, latencies = [], [], [], [], []
                for q in answerable:
                    started = time.perf_counter()
                    results = retriever.retrieve(
                        query=q["question"],
                        document_id=documents[with_prefix],
                        owner_id=owner,
                        top_k=top_k,
                        mode=mode,  # type: ignore[arg-type]
                    )
                    latencies.append((time.perf_counter() - started) * 1000)
                    texts = [r.raw_text for r in results]
                    r3.append(recall_at_k(texts, q["evidence"], 3))
                    r6.append(recall_at_k(texts, q["evidence"], 6))
                    rr.append(reciprocal_rank(texts, q["evidence"]))
                    if q.get("pages"):
                        pages_hit.append(
                            page_hit([(r.page_start, r.page_end) for r in results], q["pages"], 6)
                        )
                rows.append(
                    (
                        label,
                        mean(r3),
                        mean(r6),
                        mean(pages_hit),
                        mean(rr),
                        percentile(latencies, 0.5),
                        percentile(latencies, 0.95),
                    )
                )

            # Top-1 cosine similarity for answerable vs no-answer questions, to choose a floor.
            def top1_similarity(question: str) -> float:
                results = retriever.retrieve(
                    query=question,
                    document_id=documents[True],
                    owner_id=owner,
                    top_k=1,
                    mode="dense",
                )
                return results[0].similarity or 0.0 if results else 0.0

            answerable_sims = [top1_similarity(q["question"]) for q in answerable]
            no_answer_sims = [
                top1_similarity(q["question"]) for q in questions if q["type"] == "no_answer"
            ]
    finally:
        with session_factory() as cleanup:
            cleanup.execute(text("DELETE FROM documents WHERE owner_id = :o"), {"o": owner})
            cleanup.commit()
        engine.dispose()

    lines = [
        f"### Retrieval ablation ({len(answerable)} answerable questions, top_k={top_k}, "
        f"embedder={embedder.model_name})",
        "",
        "| Mode | Recall@3 | Recall@6 | Page hit@6 | MRR | p50 ms | p95 ms |",
        "|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {label} | {a:.2f} | {b:.2f} | {c:.2f} | {d:.2f} | {e:.1f} | {f:.1f} |"
        for label, a, b, c, d, e, f in rows
    ]
    floor, why = suggest_similarity_floor(answerable_sims, no_answer_sims)
    lines += [
        "",
        "### Similarity floor",
        f"- Answerable top-1 similarity: {', '.join(f'{s:.3f}' for s in answerable_sims)}",
        f"- No-answer top-1 similarity: {', '.join(f'{s:.3f}' for s in no_answer_sims)}",
        f"- Suggested RETRIEVAL_MIN_SCORE: {floor if floor is not None else 'none'}. {why}",
    ]
    report = "\n".join(lines)
    print(report)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
