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
        self.constraints: list[type[BaseModel] | None] = []  # the `constrain` of each call

    def generate_structured[T: BaseModel](
        self,
        *,
        messages: Sequence[LLMMessage],
        schema: type[T],
        temperature: float,
        constrain: type[BaseModel] | None = None,
    ) -> LLMResponse[T]:
        # Like a provider that ignores the constraint: the reply is checked against `schema`
        # only, so tests can still send invented ids and see the code checks catch them.
        self.calls.append(list(messages))
        self.constraints.append(constrain)
        reply = self._handler(messages)
        parsed = schema.model_validate(reply.model_dump())
        return LLMResponse(parsed=parsed, model=self.model_name, tokens_in=10, tokens_out=5)
