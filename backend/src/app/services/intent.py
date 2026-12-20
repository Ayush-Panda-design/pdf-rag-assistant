"""Decides whether a chat message is a question or part of a letter request."""

from dataclasses import dataclass
from typing import Literal

from app.llm.base import LLMClient, LLMMessage
from app.prompt import IntentOutput, build_intent_messages


@dataclass(frozen=True)
class IntentResult:
    intent: Literal["question", "letter"]
    model: str
    tokens_in: int | None
    tokens_out: int | None


class IntentClassifier:
    def __init__(self, *, llm: LLMClient) -> None:
        self._llm = llm

    def classify(self, message: str, *, pending_letter: bool) -> IntentResult:
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_intent_messages(message, pending_letter=pending_letter)
        ]
        # Temperature 0: classification should not vary between identical messages.
        response = self._llm.generate_structured(
            messages=messages, schema=IntentOutput, temperature=0.0
        )
        return IntentResult(
            intent=response.parsed.intent,
            model=response.model,
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
        )
