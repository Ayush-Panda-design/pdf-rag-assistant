"""Asks the built-in manual questions whose answers were read off its page images.

Usage (from the backend folder; needs a database, and LLM settings in .env; two or three short AI
calls per question):
    PYTHONPATH=src uv run python -m eval.manual

An answer is right when it contains every expected fact and cites one of the pages that state it."""

import argparse
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.container import Container
from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.rag.library import read_library


def grade(case: dict[str, Any], kind: str, answer: str, pages: set[int]) -> str:
    if case.get("refuse"):
        return "right" if kind in ("insufficient_context", "chat") else "WRONG: should refuse"
    if kind != "answer":
        return "MISSED"
    absent = [e for e in case["expect"] if not re.search(e, answer, re.IGNORECASE)]
    if absent:
        return f"INCOMPLETE: no {absent}"
    return "right" if pages & set(case["pages"]) else f"OTHER PAGE: {sorted(pages)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("eval/manual.jsonl"))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--show", action="store_true", help="print every answer")
    args = parser.parse_args()
    lines = args.cases.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]

    settings = get_settings()
    session_factory = create_session_factory(create_db_engine(settings.database_url))
    container = Container(settings, session_factory)
    container.library.run(threading.Event())
    [book] = read_library()

    def ask(case: dict[str, Any]) -> tuple[str, str, list[Any]]:
        with session_factory() as session:
            reply = container.chat_service(session).handle(
                owner_id="manual-eval", document_id=book.document_id, message=case["question"]
            )
            return reply.kind, reply.answer, reply.citations

    with ThreadPoolExecutor(args.workers) as pool:
        replies = list(pool.map(ask, cases))
    right = 0
    for case, (kind, answer, citations) in zip(cases, replies, strict=True):
        pages = {p for c in citations for p in range(c.page_start, c.page_end + 1)}
        verdict = grade(case, kind, answer, pages)
        right += verdict == "right"
        print(f"{verdict:12} {case['question']}")
        if args.show or verdict != "right":
            print(f"             {kind} {sorted(pages)}: {' '.join(answer.split())[:400]}")
    print(f"{right}/{len(cases)} right")


if __name__ == "__main__":
    main()
