"""An offline LLMClient for tests. The caller supplies the reply logic."""

from collections.abc import Callable, Sequence

from pydantic import BaseModel

from app.llm.base import LLMMessage, LLMResponse

Handler = Callable[[Sequence[LLMMessage]], BaseModel]


class FakeLLM:
    """Records every call; `handler` decides the reply for a given conversation."""

    model_name = "fake-llm"

    def __init__(self, handler: Handler) -> None:
        self._handler = handler
        self.calls: list[Sequence[LLMMessage]] = []

    def generate_structured[T: BaseModel](
        self,
        *,
        messages: Sequence[LLMMessage],
        schema: type[T],
        temperature: float,
    ) -> LLMResponse[T]:
        self.calls.append(list(messages))
        reply = self._handler(messages)
        parsed = schema.model_validate(reply.model_dump())
        return LLMResponse(parsed=parsed, model=self.model_name, tokens_in=10, tokens_out=5)
