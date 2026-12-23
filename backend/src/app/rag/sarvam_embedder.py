"""Sarvam embeddings behind the Embedder protocol, with pacing, retries and typed errors.

Sarvam counts requests, not texts, against its per-minute limit. Document batches are paced
below it, which leaves room for questions. A question is never paced and gives up sooner:
someone is waiting for it.
"""

import logging
import time
from collections.abc import Sequence
from typing import Any

from app.core.errors import ProviderBusy, ProviderError
from app.core.pacing import MinutePacer
from app.core.provider_errors import is_retryable
from app.core.retry import retry_call
from app.core.sarvam import SarvamApi

logger = logging.getLogger("app.embedding")

_EMBEDDINGS_PATH = "/v2/embeddings"
_LONGEST_WAIT_SECONDS = 120.0

# The model was trained with these and the API does not add them. Changing one changes the
# vectors, so every stored document would have to be processed again.
_DOCUMENT_PREFIX = "title: none | text: "
_QUERY_PREFIX = "task: search result | query: "


def _wait_for(exc: Exception) -> float | None:
    if isinstance(exc, ProviderBusy) and exc.retry_after is not None:
        return min(_LONGEST_WAIT_SECONDS, exc.retry_after)
    return None  # the usual backoff


class SarvamEmbedder:
    def __init__(
        self,
        *,
        api: SarvamApi,
        model: str,
        dimension: int,
        batch_size: int,
        requests_per_minute: int,
        max_retries: int,
        query_max_retries: int,
        retry_base_delay: float = 0.5,
        retry_max_delay: float = 8.0,
    ) -> None:
        self._api = api
        self._model = model
        self._dimension = dimension
        self._batch_size = batch_size
        self._pacer = MinutePacer(requests_per_minute)
        self._max_retries = max_retries
        self._query_max_retries = query_max_retries
        self._retry_base_delay = retry_base_delay
        self._retry_max_delay = retry_max_delay

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        def send(batch: list[str]) -> list[list[float]]:
            self._pacer.acquire(1)  # every try counts against the limit
            return self._send(batch)

        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = [_DOCUMENT_PREFIX + t for t in texts[start : start + self._batch_size]]
            vectors.extend(
                retry_call(
                    lambda batch=batch: send(batch),  # type: ignore[misc]
                    retries=self._max_retries,
                    is_retryable=is_retryable,
                    base_delay=self._retry_base_delay,
                    max_delay=self._retry_max_delay,
                    wait_for=_wait_for,
                )
            )
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return retry_call(
            lambda: self._send([_QUERY_PREFIX + text]),
            retries=self._query_max_retries,
            is_retryable=is_retryable,
        )[0]

    def _send(self, batch: list[str]) -> list[list[float]]:
        started = time.perf_counter()
        try:
            data = self._api.post(_EMBEDDINGS_PATH, {"model": self._model, "input": batch})
            vectors = self._vectors(data, len(batch))
        except Exception as exc:
            logger.warning(
                "embedding_request_failed",
                extra={
                    "ctx": {
                        "error": type(exc).__name__,
                        "will_retry": is_retryable(exc),
                        "reason": getattr(exc, "reason", None),
                    }
                },
            )
            raise
        logger.info(
            "embedding_request",
            extra={
                "ctx": {
                    "texts": len(batch),
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                }
            },
        )
        return vectors

    def _vectors(self, data: dict[str, Any], expected: int) -> list[list[float]]:
        """The vectors in the order the texts were sent; each item says which text it is for."""
        try:
            by_index = {item["index"]: item["embedding"] for item in data["data"]}
            vectors = [[float(x) for x in by_index[i]] for i in range(expected)]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError(
                "The provider returned embeddings of an unexpected shape.",
                reason=f"no usable vector for each of {expected} texts",
            ) from exc
        if len(by_index) != expected or any(len(v) != self._dimension for v in vectors):
            raise ProviderError(
                "The provider returned embeddings of an unexpected shape.",
                reason=(
                    f"{len(by_index)} vectors of length {len(vectors[0])} for {expected} texts; "
                    f"EMBEDDING_DIM is {self._dimension}"
                ),
            )
        return vectors
