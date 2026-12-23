"""Checks that each message in eval/routing.jsonl is sent to the right place.

Usage (from the backend folder; needs LLM settings in .env, makes one short AI call per message):
    uv run python -m eval.routing --pause 5

The worst mistake is a real question that gets small talk, so those are counted separately.
Messages we recognise without a model are checked for free.
"""

import argparse
import json
import time
from pathlib import Path

from app.container import build_llm
from app.core.config import get_settings
from app.services.intent import IntentClassifier
from app.services.shortcuts import match_shortcut

WORK = {"question", "letter", "letter_edit", "order_rules"}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cases", type=Path, default=Path("eval/routing.jsonl"))
    parser.add_argument("--pause", type=float, default=5, help="seconds between AI calls")
    parser.add_argument("--order", action="store_true", help="only those with a court order")
    args = parser.parse_args()

    classifier = IntentClassifier(llm=build_llm(get_settings()))
    lines = args.cases.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    if args.order:
        cases = [case for case in cases if "order" in case]
    right = calls = missed_questions = 0
    for case in cases:
        message, expected = case["message"], case["intent"]
        got: str | None = match_shortcut(message, awaiting_reply=False)
        if got is None:
            if calls:
                time.sleep(args.pause)
            calls += 1
            got = classifier.classify(
                message,
                pending_letter=False,
                finished_letter=expected == "letter_edit",
                court_order=case.get("order", False),
            ).intent
        if got == expected:
            right += 1
            continue
        # "off_topic" still searches the document, so it can't hide an answer.
        missed_questions += expected in WORK and got not in WORK | {"off_topic"}
        print(f"WRONG {message!r}: expected {expected}, got {got}")
    print(f"{right}/{len(cases)} right, {missed_questions} real requests missed, {calls} AI calls")


if __name__ == "__main__":
    main()
