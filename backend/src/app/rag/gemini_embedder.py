"""Gemini embeddings behind the Embedder protocol, with retries and typed errors.

Gemini counts every text in a batch as one request against its per-minute limit. Document
batches are therefore paced below it, which leaves room for questions, and a refused batch
waits until the limit resets. A question is never paced: someone is waiting for it.
"""

from collections.abc import Callable, Sequence

from google import genai
from google.genai import types

from app.core.errors import ProviderBusy, ProviderError
from app.core.pacing import MinutePacer
from app.core.provider_errors import is_retryable, translate_provider_error
from app.core.retry import retry_call

# Per-minute limits reset within a minute, so this wait always reaches the next one.
_MINUTE_RESET_SECONDS = 61.0
_LONGEST_WAIT_SECONDS = 120.0


def _limit_reset(exc: Exception) -> float | None:
    if not isinstance(exc, ProviderBusy):
        return None
    if exc.retry_after is None:
        return _MINUTE_RESET_SECONDS
    return min(_LONGEST_WAIT_SECONDS, exc.retry_after + 1)


class GeminiEmbedder:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        dimension: int,
        batch_size: int,
        timeout_seconds: float,
        max_retries: int,
        retry_base_delay: float = 0.5,
        retry_max_delay: float = 8.0,
        base_url: str | None = None,
        pacer: MinutePacer | None = None,
    ) -> None:
        self._pacer = pacer
        self._model = model
        self._dimension = dimension
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._retry_base_delay = retry_base_delay
        self._retry_max_delay = retry_max_delay
        options = types.HttpOptions(timeout=int(timeout_seconds * 1000), base_url=base_url)
        self._client = genai.Client(api_key=api_key, http_options=options)

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = list(texts[start : start + self._batch_size])
            if self._pacer is not None:
                self._pacer.acquire(len(batch))
            vectors.extend(self._embed(batch, "RETRIEVAL_DOCUMENT", wait_for=_limit_reset))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "RETRIEVAL_QUERY")[0]

    def _embed(
        self,
        batch: list[str],
        task_type: str,
        *,
        wait_for: Callable[[Exception], float | None] | None = None,
    ) -> list[list[float]]:
        def call() -> list[list[float]]:
            try:
                response = self._client.models.embed_content(
                    model=self._model,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        task_type=task_type, output_dimensionality=self._dimension
                    ),
                )
            except Exception as exc:
                raise translate_provider_error(exc) from exc
            vectors = [list(e.values or []) for e in response.embeddings or []]
            if len(vectors) != len(batch) or any(len(v) != self._dimension for v in vectors):
                raise ProviderError(
                    "The provider returned embeddings of an unexpected shape.",
                    reason=f"{len(vectors)} vectors for {len(batch)} texts",
                )
            return vectors

        return retry_call(
            call,
            retries=self._max_retries,
            is_retryable=is_retryable,
            base_delay=self._retry_base_delay,
            max_delay=self._retry_max_delay,
            wait_for=wait_for,
        )
