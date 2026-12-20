"""Maps Gemini SDK and HTTP failures to the app's typed errors, shared by every Gemini adapter."""

import httpx
from google.genai import errors as genai_errors

from app.core.errors import ProviderBusy, ProviderError, ProviderTimeout


class TransientProviderError(ProviderError):
    """A 5xx or network failure. Retried, and surfaced as ProviderError if retries run out."""


def translate_provider_error(exc: Exception) -> Exception:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeout()
    if isinstance(exc, genai_errors.APIError):
        if exc.code == 429:
            return ProviderBusy()
        if exc.code >= 500:
            return TransientProviderError()
        return ProviderError()
    if isinstance(exc, httpx.TransportError):
        return TransientProviderError()
    return exc


def is_retryable(exc: Exception) -> bool:
    return isinstance(exc, ProviderBusy | ProviderTimeout | TransientProviderError)
