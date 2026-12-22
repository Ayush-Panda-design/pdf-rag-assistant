"""Gemini embeddings behind the Embedder protocol, with retries and typed errors.

Gemini counts every text in a batch as one request against its per-minute limit. Document
batches are therefore paced below it, which leaves room for questions, and a refused batch
goes to another configured project or waits until the limit resets. A question is never paced:
someone is waiting for it.
"""

import logging
import time
from collections.abc import Sequence

from google import genai
from google.genai import types

from app.core.errors import ProviderBusy, ProviderError, ProviderQuotaExhausted
from app.core.provider_errors import (
    ProviderCredentialRejected,
    is_retryable,
    translate_provider_error,
)
from app.core.retry import retry_call
from app.rag.gemini_keys import GeminiKeyManager, Lease, limit_reset

logger = logging.getLogger("app.embedding")


def _wait_for(exc: Exception) -> float | None:
    if not isinstance(exc, ProviderBusy):
        return None  # an outage or a timeout: the usual backoff
    # For a project's own limit the key manager does the waiting, until the first is free.
    return 0.0 if exc.project_quota else limit_reset(exc)


class GeminiEmbedder:
    def __init__(
        self,
        *,
        keys: GeminiKeyManager,
        model: str,
        dimension: int,
        batch_size: int,
        timeout_seconds: float,
        max_retries: int,
        retry_base_delay: float = 0.5,
        retry_max_delay: float = 8.0,
        base_url: str | None = None,
    ) -> None:
        self._keys = keys
        self._model = model
        self._dimension = dimension
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._retry_base_delay = retry_base_delay
        self._retry_max_delay = retry_max_delay
        options = types.HttpOptions(timeout=int(timeout_seconds * 1000), base_url=base_url)
        self._clients = {
            c.name: genai.Client(api_key=c.api_key, http_options=options) for c in keys.credentials
        }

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
            vectors.extend(self._embed(batch, "RETRIEVAL_DOCUMENT", urgent=False))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "RETRIEVAL_QUERY", urgent=True)[0]

    def _embed(self, batch: list[str], task_type: str, *, urgent: bool) -> list[list[float]]:
        return retry_call(
            lambda: self._send_to_any_project(batch, task_type, urgent=urgent),
            retries=self._max_retries,
            is_retryable=is_retryable,
            base_delay=self._retry_base_delay,
            max_delay=self._retry_max_delay,
            wait_for=None if urgent else _wait_for,
        )

    def _send_to_any_project(
        self, batch: list[str], task_type: str, *, urgent: bool
    ) -> list[list[float]]:
        """One try, moving on while a project or key is refused and another can take over."""
        tries_left = len(self._keys.credentials)
        while True:
            lease = self._keys.lease(len(batch), urgent=urgent)
            tries_left -= 1
            try:
                return self._send(lease, batch, task_type)
            except (ProviderBusy, ProviderQuotaExhausted, ProviderCredentialRejected) as exc:
                if not isinstance(exc, ProviderCredentialRejected) and not exc.project_quota:
                    self._failed(lease, exc)
                    raise
                error = self._keys.refused(lease, exc)
                if error is not None:
                    raise error from exc
                if tries_left <= 0:
                    raise
            except Exception as exc:
                self._failed(lease, exc)
                raise

    def _failed(self, lease: Lease, exc: Exception) -> None:
        self._keys.failed(lease)
        logger.warning(
            "embedding_request_failed",
            extra={
                "ctx": {
                    "project": lease.credential.project,
                    "error": type(exc).__name__,
                    "will_retry": is_retryable(exc),
                    "reason": getattr(exc, "reason", None),
                }
            },
        )

    def _send(self, lease: Lease, batch: list[str], task_type: str) -> list[list[float]]:
        started = time.perf_counter()
        try:
            response = self._clients[lease.credential.name].models.embed_content(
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
        usage = self._keys.succeeded(lease)
        logger.info(
            "embedding_request",
            extra={
                "ctx": {
                    "project": lease.credential.project,
                    "texts": len(batch),
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                    "project_requests": usage.requests,
                    "project_failed": usage.failed,
                    "project_quota_refusals": usage.quota_refusals,
                }
            },
        )
        return vectors
