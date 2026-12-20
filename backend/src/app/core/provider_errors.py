"""Maps Gemini SDK and HTTP failures to the app's typed errors, shared by every Gemini adapter."""

import httpx
from google.genai import errors as genai_errors

from app.core.errors import ProviderBusy, ProviderError, ProviderQuotaExhausted, ProviderTimeout


class TransientProviderError(ProviderError):
    """A 5xx or network failure. Retried, and surfaced as ProviderError if retries run out."""


def translate_provider_error(exc: Exception) -> Exception:
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeout()
    if isinstance(exc, genai_errors.APIError):
        if exc.code == 429:
            if _is_daily_quota(exc):
                return ProviderQuotaExhausted()
            return ProviderBusy()
        if exc.code >= 500:
            return TransientProviderError()
        return ProviderError()
    if isinstance(exc, httpx.TransportError):
        return TransientProviderError()
    return exc


def is_retryable(exc: Exception) -> bool:
    return isinstance(exc, ProviderBusy | ProviderTimeout | TransientProviderError)


def _is_daily_quota(exc: genai_errors.APIError) -> bool:
    """Google says "per day" when a daily cap is spent; waiting seconds will not help then."""
    text = str(exc).lower()
    return "per day" in text or "perday" in text
