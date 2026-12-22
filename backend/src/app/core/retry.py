"""Bounded retries with exponential backoff and full jitter."""

import random
import time
from collections.abc import Callable


def retry_call[T](
    func: Callable[[], T],
    *,
    retries: int,
    is_retryable: Callable[[Exception], bool],
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    sleep: Callable[[float], None] | None = None,  # time.sleep
    rng: Callable[[], float] = random.random,
    wait_for: Callable[[Exception], float | None] | None = None,
) -> T:
    """Call func, retrying only errors that is_retryable approves, at most `retries` times.

    wait_for may name the exact wait an error calls for (a rate limit that resets at a known
    time); None from it means the usual backoff."""
    attempt = 0
    while True:
        try:
            return func()
        except Exception as exc:
            if attempt >= retries or not is_retryable(exc):
                raise
            wait = wait_for(exc) if wait_for is not None else None
            if wait is None:
                wait = rng() * min(max_delay, base_delay * (2**attempt))  # full jitter
            (sleep or time.sleep)(wait)
            attempt += 1
