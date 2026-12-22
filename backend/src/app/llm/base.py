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
        constrain: type[BaseModel] | None = None,
    ) -> LLMResponse[T]:
        """Return a model response validated against `schema`.

        `constrain` is a stricter version of `schema` (for example with source ids as an enum)
        that providers supporting constrained decoding send instead of `schema`. The reply is
        still validated against `schema`, so a provider that ignores the constraint is caught by
        the caller's own checks rather than failing the request.

        Implementations map provider failures to the typed errors in app.core.errors.
        """
        ...
