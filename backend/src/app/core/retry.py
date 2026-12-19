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
    sleep: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
) -> T:
    """Call func, retrying only errors that is_retryable approves, at most `retries` times."""
    attempt = 0
    while True:
        try:
            return func()
        except Exception as exc:
            if attempt >= retries or not is_retryable(exc):
                raise
            ceiling = min(max_delay, base_delay * (2**attempt))
            sleep(rng() * ceiling)  # full jitter
            attempt += 1
