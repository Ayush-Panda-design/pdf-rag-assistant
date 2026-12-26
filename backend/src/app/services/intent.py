"""Decides what a chat message is (a question, a letter request, small talk...) and rewrites it
into a standalone question so it can be searched without the surrounding conversation."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.core.text import gist
from app.core.timing import StageTimer
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    INTENT_PROMPT_VERSION,
    Intent,
    IntentOutput,
    TranscriptTurn,
    build_intent_messages,
)
from app.services.turn import GenerationRecord, generation_record

_MAX_STANDALONE_CHARS = 600
MAX_READ_CHARS = 2000  # of a message: enough to see what is wanted, and quick for a long one


@dataclass(frozen=True)
class IntentResult:
    intent: Intent
    standalone_question: str
    # Whether the message needs what the user told earlier in the chat ("write a letter for him").
    earlier: Literal["no", "yes", "unclear"] = "no"
    model: str | None = None  # None when no model was needed
    tokens_in: int | None = None
    tokens_out: int | None = None
    generation: GenerationRecord | None = None  # None when no model was needed


class IntentClassifier:
    def __init__(self, *, llm: LLMClient) -> None:
        self._llm = llm

    def classify(
        self,
        message: str,
        *,
        pending_letter: bool,
        finished_letter: bool = False,
        court_order: bool = False,
        recent: Sequence[TranscriptTurn] = (),
        earlier: Sequence[str] = (),
    ) -> IntentResult:
        """`court_order`: there is one to compare with the rule book. `earlier` is what the user
        wrote before the `recent` messages."""
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_intent_messages(
                gist(message, MAX_READ_CHARS),
                pending_letter=pending_letter,
                finished_letter=finished_letter,
                court_order=court_order,
                recent=recent,
                earlier=earlier,
            )
        ]
        # Temperature 0: classification should not vary between identical messages.
        timer = StageTimer()
        with timer.stage("llm"):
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
        if intent == "order_rules" and not court_order:
            intent = "question"
        return IntentResult(
            intent=intent,
            standalone_question=rewritten,
            earlier=response.parsed.earlier if recent else "no",
            model=response.model,
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
            generation=generation_record(
                kind="intent",
                prompt_version=INTENT_PROMPT_VERSION,
                messages=messages,
                schema=IntentOutput,
                response=response,
                temperature=0.0,
                latency_ms=timer.timings_ms.get("llm"),
            ),
        )
