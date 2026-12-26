"""Checks that each message in eval/routing.jsonl is sent to the right place.

Usage (from the backend folder; needs LLM settings in .env, makes one short AI call per message):
    uv run python -m eval.routing --pause 5

The worst mistake is a real question that gets small talk, so those are counted separately.
Messages we recognise without a model are checked for free.
A case with a "chat" is a follow-up: "earlier" says whether the message needs what was told in that
chat, "keeps" lists words the rewritten question must have and "drops" words it must not.
"""

import argparse
import json
import time
from pathlib import Path

from app.container import build_llm
from app.core.config import get_settings
from app.services.intent import IntentClassifier
from app.services.shortcuts import match_shortcut
from app.services.transcript import HistoryItem, older_messages, recent_turns

WORK = {"question", "letter", "letter_edit", "order_rules"}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cases", type=Path, default=Path("eval/routing.jsonl"))
    parser.add_argument("--pause", type=float, default=5, help="seconds between AI calls")
    parser.add_argument("--order", action="store_true", help="only those with a court order")
    parser.add_argument("--chat", action="store_true", help="only the follow-ups in a chat")
    args = parser.parse_args()

    classifier = IntentClassifier(llm=build_llm(get_settings()))
    lines = args.cases.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    if args.order:
        cases = [case for case in cases if "order" in case]
    if args.chat:
        cases = [case for case in cases if "chat" in case]
    right = calls = missed_questions = 0
    for case in cases:
        message, expected = case["message"], case["intent"]
        got: str | None = match_shortcut(message, awaiting_reply=False)
        history = [HistoryItem(role, None, said) for role, said in case.get("chat", [])]
        wrong: list[str] = []
        if got is None:
            if calls:
                time.sleep(args.pause)
            calls += 1
            result = classifier.classify(
                message,
                pending_letter=False,
                finished_letter=expected == "letter_edit",
                court_order=case.get("order", False),
                recent=recent_turns(history),
                earlier=older_messages(history),
            )
            got = result.intent
            if result.earlier != case.get("earlier", "no"):
                wrong.append(f"earlier is {result.earlier}")
            asked = result.standalone_question.lower()
            wrong += [f"lost {w!r}" for w in case.get("keeps", []) if w.lower() not in asked]
            wrong += [f"kept {w!r}" for w in case.get("drops", []) if w.lower() in asked]
            if wrong:
                wrong.append(f"asked {result.standalone_question!r}")
        if got == expected and not wrong:
            right += 1
            continue
        # "off_topic" still searches the document, so it can't hide an answer.
        missed_questions += expected in WORK and got not in WORK | {"off_topic"}
        print(f"WRONG {message!r}: expected {expected}, got {got}", *wrong, sep="; ")
    print(f"{right}/{len(cases)} right, {missed_questions} real requests missed, {calls} AI calls")


if __name__ == "__main__":
    main()
