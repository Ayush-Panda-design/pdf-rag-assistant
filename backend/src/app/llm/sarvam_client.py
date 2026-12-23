"""Sarvam text generation behind the LLMClient protocol, with retries, a circuit breaker and
typed errors."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.breaker import CircuitBreaker
from app.core.errors import ProviderError
from app.core.provider_errors import is_retryable
from app.core.retry import retry_call
from app.core.sarvam import SarvamApi
from app.llm.base import LLMMessage, LLMResponse

_CHAT_PATH = "/v2/chat/completions"


class SarvamLLMClient:
    def __init__(
        self,
        *,
        api: SarvamApi,
        model: str,
        max_output_tokens: int,
        reasoning_effort: str | None,  # None switches thinking off
        max_retries: int,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._api = api
        self._model = model
        self._max_output_tokens = max_output_tokens
        self._reasoning_effort = reasoning_effort
        self._max_retries = max_retries
        self._breaker = breaker

    def generate_structured[T: BaseModel](
        self,
        *,
        messages: Sequence[LLMMessage],
        schema: type[T],
        temperature: float,
        constrain: type[BaseModel] | None = None,
    ) -> LLMResponse[T]:
        body = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": self._max_output_tokens,
            # Sent even when null: leaving it out means thinking is on.
            "reasoning_effort": self._reasoning_effort,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": strict_schema(constrain or schema),
                },
            },
        }

        def call_with_retries() -> dict[str, Any]:
            return retry_call(
                lambda: self._api.post(_CHAT_PATH, body),
                retries=self._max_retries,
                is_retryable=is_retryable,
            )

        # As for Gemini: only outages and timeouts that outlasted the retries open the breaker.
        data = (
            self._breaker.call(call_with_retries, counts=is_retryable)
            if self._breaker is not None
            else call_with_retries()
        )

        text, finish = _reply(data)
        if not text:
            raise ProviderError(
                "The provider returned an empty response.",
                reason=f"empty reply (finish_reason={finish})",
            )
        try:
            parsed = schema.model_validate_json(text)
        except ValidationError as exc:
            # "length" means the reply was cut off. The reply itself is not logged, since it
            # quotes the document.
            raise ProviderError(
                "The provider returned a response in an unexpected format.",
                reason=(
                    f"reply did not match {schema.__name__}: {exc.error_count()} errors, "
                    f"{len(text)} chars (finish_reason={finish})"
                ),
            ) from exc

        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return LLMResponse(
            parsed=parsed,
            model=self._model,
            tokens_in=usage.get("prompt_tokens"),
            tokens_out=usage.get("completion_tokens"),
        )


def _reply(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """The reply's text and why the model stopped."""
    try:
        choice = data["choices"][0]
        return choice["message"]["content"], choice.get("finish_reason")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ProviderError(reason="chat reply without choices") from exc


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema in the form strict mode documents: every object lists all its
    properties as required and allows no others. References are written out in place, so the
    provider needs no support for them (our schemas are never recursive)."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def strict(node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            target = definitions[node["$ref"].rsplit("/", 1)[-1]]
            node = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
        out = {k: v for k, v in node.items() if k not in ("title", "default")}
        if "properties" in out:
            out["properties"] = {name: strict(p) for name, p in out["properties"].items()}
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        if isinstance(out.get("items"), dict):
            out["items"] = strict(out["items"])
        if "anyOf" in out:
            out["anyOf"] = [strict(option) for option in out["anyOf"]]
        return out

    return strict(schema)
