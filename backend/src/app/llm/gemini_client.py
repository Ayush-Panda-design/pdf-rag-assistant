"""Gemini text generation behind the LLMClient protocol, with retries, a circuit breaker and
typed errors."""

from collections.abc import Sequence

from google import genai
from google.genai import types
from pydantic import BaseModel, ValidationError

from app.core.breaker import CircuitBreaker
from app.core.errors import ProviderError
from app.core.provider_errors import is_retryable, translate_provider_error
from app.core.retry import retry_call
from app.llm.base import LLMMessage, LLMResponse


class GeminiLLMClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        max_retries: int,
        base_url: str | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._model = model
        self._max_retries = max_retries
        self._breaker = breaker
        options = types.HttpOptions(timeout=int(timeout_seconds * 1000), base_url=base_url)
        self._client = genai.Client(api_key=api_key, http_options=options)

    def generate_structured[T: BaseModel](
        self,
        *,
        messages: Sequence[LLMMessage],
        schema: type[T],
        temperature: float,
        constrain: type[BaseModel] | None = None,
    ) -> LLMResponse[T]:
        system = "\n\n".join(m.content for m in messages if m.role == "system") or None
        contents = [
            types.Content(
                role="model" if m.role == "assistant" else "user",
                parts=[types.Part(text=m.content)],
            )
            for m in messages
            if m.role != "system"
        ]
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            response_mime_type="application/json",
            # Gemini enforces enums in the response schema, so the stricter one goes to it.
            response_schema=constrain or schema,
        )

        def call() -> types.GenerateContentResponse:
            try:
                return self._client.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
            except Exception as exc:
                raise translate_provider_error(exc) from exc

        def call_with_retries() -> types.GenerateContentResponse:
            return retry_call(call, retries=self._max_retries, is_retryable=is_retryable)

        # Only outages and timeouts that outlasted the retries count towards opening the breaker;
        # a refused request or a spent quota says nothing about whether the provider is up.
        response = (
            self._breaker.call(call_with_retries, counts=is_retryable)
            if self._breaker is not None
            else call_with_retries()
        )

        # A blocked or empty reply has no text; a malformed one fails validation. Neither is
        # retried: the same prompt would most likely fail the same way.
        text = response.text
        if not text:
            raise ProviderError(
                "The provider returned an empty response.",
                reason=f"empty reply ({_finish(response)})",
            )
        try:
            parsed = schema.model_validate_json(text)
        except ValidationError as exc:
            # The counts and the finish reason tell a cut-off reply from a wrong shape; the
            # reply itself is not logged, since it quotes the document.
            raise ProviderError(
                "The provider returned a response in an unexpected format.",
                reason=(
                    f"reply did not match {schema.__name__}: {exc.error_count()} errors, "
                    f"{len(text)} chars ({_finish(response)})"
                ),
            ) from exc

        usage = response.usage_metadata
        return LLMResponse(
            parsed=parsed,
            model=self._model,
            tokens_in=usage.prompt_token_count if usage else None,
            tokens_out=usage.candidates_token_count if usage else None,
        )


def _finish(response: types.GenerateContentResponse) -> str:
    """Why Gemini stopped, e.g. "finish_reason=MAX_TOKENS" or "block_reason=SAFETY"."""
    parts: list[str] = []
    feedback = getattr(response, "prompt_feedback", None)
    block = getattr(feedback, "block_reason", None)
    if block:
        parts.append(f"block_reason={getattr(block, 'name', block)}")
    candidates = getattr(response, "candidates", None) or []
    finish = getattr(candidates[0], "finish_reason", None) if candidates else None
    if finish:
        parts.append(f"finish_reason={getattr(finish, 'name', finish)}")
    return ", ".join(parts) or "no finish reason"
