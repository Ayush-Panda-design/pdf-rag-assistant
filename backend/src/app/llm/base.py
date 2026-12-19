"""Provider-neutral LLM contract. Gemini, Claude and test fakes all implement LLMClient."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel


@dataclass(frozen=True)
class LLMMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMResponse[T: BaseModel]:
    parsed: T
    model: str
    tokens_in: int | None
    tokens_out: int | None


class LLMClient(Protocol):
    def generate_structured[T: BaseModel](
        self,
        *,
        messages: Sequence[LLMMessage],
        schema: type[T],
        temperature: float,
    ) -> LLMResponse[T]:
        """Return a model response validated against `schema`.

        Implementations map provider failures to the typed errors in app.core.errors.
        """
        ...
