"""Decides what a chat message is (a question, a letter request, small talk...) and rewrites it
into a standalone question so it can be searched without the surrounding conversation."""

from collections.abc import Sequence
from dataclasses import dataclass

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

_MAX_STANDALONE_CHARS = 400


@dataclass(frozen=True)
class IntentResult:
    intent: Intent
    standalone_question: str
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
    ) -> IntentResult:
        """`court_order`: there is one to compare with the rule book."""
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_intent_messages(
                message,
                pending_letter=pending_letter,
                finished_letter=finished_letter,
                court_order=court_order,
                recent=recent,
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
