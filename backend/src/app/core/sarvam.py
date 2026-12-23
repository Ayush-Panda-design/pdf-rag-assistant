"""One HTTP call to Sarvam's API, with its failures mapped to the app's typed errors.

Shared by the chat client and the embedder, which add their own retries. With several keys, a key
that is out of credits or refused is set aside and the same call is made with the next one, so
the officer's request carries on. A rate limit is waited for and never moves a call to another
key.
"""

import logging
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from app.core.errors import ProviderBusy, ProviderError, ProviderQuotaExhausted
from app.core.provider_errors import (
    ProviderCredentialRejected,
    TransientProviderError,
    translate_provider_error,
)

logger = logging.getLogger("app.sarvam")

_REASON_LIMIT = 300
_SET_ASIDE_SECONDS = 600.0  # then the key is tried again: it may have been topped up


class SarvamApi:
    def __init__(
        self,
        *,
        api_keys: Sequence[str],  # used in this order
        base_url: str,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,  # tests answer in place of the network
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_keys:
            raise ValueError("at least one Sarvam key is needed")
        self._keys = tuple(api_keys)
        self._clock = clock
        self._until: dict[int, float] = {}  # keys set aside, and when each is tried again
        self._lock = threading.Lock()
        self._http = httpx.Client(base_url=base_url, timeout=timeout_seconds, transport=transport)

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        failures: list[ProviderQuotaExhausted | ProviderCredentialRejected] = []
        for number in self._order():
            try:
                data = self._call(self._keys[number], path, body)
            except (ProviderQuotaExhausted, ProviderCredentialRejected) as exc:
                failures.append(exc)
                self._set_aside(number, exc)
                continue
            with self._lock:
                self._until.pop(number, None)
            return data
        # Out of credits says more than refused: topping up any of those keys helps.
        raise next((f for f in failures if isinstance(f, ProviderQuotaExhausted)), failures[0])

    def _order(self) -> list[int]:
        """The keys as listed, those set aside last: when no other is left they are tried again,
        so that a top-up works at once."""
        now = self._clock()
        with self._lock:
            aside = {n for n, until in self._until.items() if until > now}
        return sorted(range(len(self._keys)), key=lambda n: (n in aside, n))

    def _set_aside(self, number: int, exc: Exception) -> None:
        now = self._clock()
        with self._lock:
            known = self._until.get(number, 0.0) > now
            self._until[number] = now + _SET_ASIDE_SECONDS
        if not known:
            out = isinstance(exc, ProviderQuotaExhausted)
            logger.warning(
                "sarvam_key_set_aside",
                extra={
                    "ctx": {
                        "key": f"{number + 1} of {len(self._keys)}",  # its place, never the key
                        "why": "out of credits" if out else "refused",
                    }
                },
            )

    def _call(self, key: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(path, json=body, headers={"api-subscription-key": key})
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
