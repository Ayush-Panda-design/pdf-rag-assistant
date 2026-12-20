"""Decides whether a chat message is a question or part of a letter request, and rewrites it
into a standalone question so it can be searched without the surrounding conversation."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.llm.base import LLMClient, LLMMessage
from app.prompt import IntentOutput, TranscriptTurn, build_intent_messages

_MAX_STANDALONE_CHARS = 400


@dataclass(frozen=True)
class IntentResult:
    intent: Literal["question", "letter", "letter_edit"]
    standalone_question: str
    model: str
    tokens_in: int | None
    tokens_out: int | None


class IntentClassifier:
    def __init__(self, *, llm: LLMClient) -> None:
        self._llm = llm

    def classify(
        self,
        message: str,
        *,
        pending_letter: bool,
        finished_letter: bool = False,
        recent: Sequence[TranscriptTurn] = (),
    ) -> IntentResult:
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_intent_messages(
                message,
                pending_letter=pending_letter,
                finished_letter=finished_letter,
                recent=recent,
            )
        ]
        # Temperature 0: classification should not vary between identical messages.
        response = self._llm.generate_structured(
            messages=messages, schema=IntentOutput, temperature=0.0
        )
        rewritten = " ".join(response.parsed.standalone_question.split())
        # Never trust the rewrite blindly: empty or runaway output falls back to the user's words.
        if not rewritten or len(rewritten) > _MAX_STANDALONE_CHARS:
            rewritten = message
        intent = response.parsed.intent
        if intent == "letter_edit" and not finished_letter:
            intent = "letter"  # there is nothing to edit yet
        return IntentResult(
            intent=intent,
            standalone_question=rewritten,
            model=response.model,
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
        )
