"""Maps Gemini SDK and HTTP failures to the app's typed errors, shared by every Gemini adapter."""

import re

import httpx
from google.genai import errors as genai_errors

from app.core.errors import ProviderBusy, ProviderError, ProviderQuotaExhausted, ProviderTimeout


class TransientProviderError(ProviderError):
    """A 5xx or network failure. Retried, and surfaced as ProviderError if retries run out."""


class ProviderCredentialRejected(ProviderError):
    """The key or its project is not allowed to make the call: revoked, invalid, or the API is
    switched off. Retrying with the same key does not help."""


_REASON_LIMIT = 300
_RETRY_DELAY = re.compile(r"""['"]retryDelay['"]\s*:\s*['"](\d+(?:\.\d+)?)s['"]""")


def translate_provider_error(exc: Exception) -> Exception:
    reason = describe_provider_failure(exc)
    if isinstance(exc, httpx.TimeoutException):
        return ProviderTimeout(reason=reason)
    if isinstance(exc, genai_errors.APIError):
        if exc.code == 429:
            if _is_daily_quota(exc):
                return ProviderQuotaExhausted(reason=reason, project_quota=_is_project_quota(exc))
            return ProviderBusy(
                reason=reason,
                retry_after=_retry_after(exc),
                project_quota=_is_project_quota(exc),
            )
        if exc.code >= 500:
            return TransientProviderError(reason=reason)
        if exc.code in (401, 403) or _is_invalid_key(exc):
            return ProviderCredentialRejected(reason=reason)
        return ProviderError(reason=reason)
    if isinstance(exc, httpx.TransportError):
        return TransientProviderError(reason=reason)
    return exc


def describe_provider_failure(exc: Exception) -> str:
    """A short, log-safe account of a failed call: Google's status and message, or the network
    error's type. The API key travels in a header, not in these, and the log formatter redacts
    key-shaped text anyway."""
    if isinstance(exc, genai_errors.APIError):
        text = f"HTTP {exc.code} {exc.status or ''}: {exc.message or ''}".strip(": ")
    else:
        text = type(exc).__name__
    return " ".join(text.split())[:_REASON_LIMIT]


def is_retryable(exc: Exception) -> bool:
    return isinstance(exc, ProviderBusy | ProviderTimeout | TransientProviderError)


def _retry_after(exc: genai_errors.APIError) -> float | None:
    """The wait Google asks for in a 429 (google.rpc.RetryInfo, e.g. "retryDelay": "37s")."""
    match = _RETRY_DELAY.search(str(exc))
    return float(match.group(1)) if match else None


def _is_project_quota(exc: genai_errors.APIError) -> bool:
    """Whether a 429 names a quota of the project (google.rpc.QuotaFailure, for example
    "...PerMinutePerProjectPerModel"). One that does not may be Google running short of capacity,
    which every project would meet."""
    text = str(exc).lower()
    return "perproject" in text or "per project" in text or "quota exceeded for metric" in text


def _is_invalid_key(exc: genai_errors.APIError) -> bool:
    """Gemini answers a bad key with 400 INVALID_ARGUMENT, like a bad request."""
    text = str(exc).lower()
    return "api_key_invalid" in text or "api key not valid" in text or "api key expired" in text


def _is_daily_quota(exc: genai_errors.APIError) -> bool:
    """Google says "per day" when a daily cap is spent; waiting seconds will not help then."""
    text = str(exc).lower()
    return "per day" in text or "perday" in text
