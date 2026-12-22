"""A circuit breaker for calls to an outside provider.

After `failure_threshold` consecutive failures the breaker opens and calls fail at once with
ProviderUnavailable, instead of each one waiting out its own timeout and retries. After
`reset_seconds` one trial call is let through (half-open): success closes the breaker, failure
opens it again. Thread-safe; one breaker is shared by every request using the same client.
"""

import threading
import time
from collections.abc import Callable

from app.core.errors import ProviderUnavailable


class CircuitBreaker:
    def __init__(
        self,
        *,
        failure_threshold: int,
        reset_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._reset = reset_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None
        self._trial_running = False

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "closed"
            if self._clock() - self._opened_at < self._reset:
                return "open"
            return "half_open"

    def call[T](self, func: Callable[[], T], *, counts: Callable[[Exception], bool]) -> T:
        """Run func unless the breaker is open. `counts` says which errors are the provider's
        fault (outage, timeout) and so count towards opening; others (a bad request, a reply in
        the wrong format) pass through without changing the breaker."""
        trial = self._admit()
        try:
            result = func()
        except Exception as exc:
            self._record(failed=counts(exc), trial=trial)
            raise
        self._record(failed=False, trial=trial)
        return result

    def _admit(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return False
            if self._clock() - self._opened_at < self._reset or self._trial_running:
                raise ProviderUnavailable(reason="circuit breaker open")
            self._trial_running = True
            return True

    def _record(self, *, failed: bool, trial: bool) -> None:
        with self._lock:
            if trial:
                self._trial_running = False
            if failed:
                self._failures += 1
                if trial or self._failures >= self._threshold:
                    self._opened_at = self._clock()
            elif trial or self._opened_at is None:
                self._failures = 0
                self._opened_at = None
