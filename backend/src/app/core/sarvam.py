"""One HTTP call to Sarvam's API, with its failures mapped to the app's typed errors.

Shared by the chat client and the embedder, which add their own retries.
"""

from typing import Any

import httpx

from app.core.errors import ProviderBusy, ProviderError, ProviderQuotaExhausted
from app.core.provider_errors import (
    ProviderCredentialRejected,
    TransientProviderError,
    translate_provider_error,
)

_REASON_LIMIT = 300


class SarvamApi:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,  # tests answer in place of the network
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url,
            headers={"api-subscription-key": api_key},
            timeout=timeout_seconds,
            transport=transport,
        )

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(path, json=body)
        except httpx.HTTPError as exc:
            raise translate_provider_error(exc) from exc
        if response.status_code != 200:
            raise _error(response)
        data = _json(response)
        if data is None:
            raise ProviderError(reason="HTTP 200 without a JSON object")
        return data


def _error(response: httpx.Response) -> Exception:
    status, reason = response.status_code, _describe(response)
    if status == 429:
        return ProviderBusy(reason=reason, retry_after=_retry_after(response))
    if status == 402:  # out of credits: waiting seconds will not help, topping up will
        return ProviderQuotaExhausted(reason=reason)
    if status in (401, 403):
        return ProviderCredentialRejected(reason=reason)
    if status >= 500:
        return TransientProviderError(reason=reason)
    return ProviderError(reason=reason)


def _describe(response: httpx.Response) -> str:
    """The status with Sarvam's own code, message and request id, which its support asks for."""
    error = (_json(response) or {}).get("error")
    details = error if isinstance(error, dict) else {}
    parts = [str(details[k]) for k in ("code", "message", "request_id") if details.get(k)]
    text = f"HTTP {response.status_code} {': '.join(parts)}"
    return " ".join(text.split())[:_REASON_LIMIT]


def _json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _retry_after(response: httpx.Response) -> float | None:
    try:
        seconds = float(response.headers.get("retry-after", ""))
    except ValueError:  # missing, or a date
        return None
    return seconds if 0 <= seconds < float("inf") else None
