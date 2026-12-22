"""Keeps calls under a provider's per-minute limit by waiting before each one."""

import threading
import time
from collections import deque
from collections.abc import Callable

_WINDOW_SECONDS = 61.0  # a minute, plus a little for clocks that disagree


class MinutePacer:
    """Allows at most `per_minute` units in any minute; 0 means no limit. Shared by threads."""

    def __init__(
        self,
        per_minute: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._limit = per_minute
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._spent: deque[tuple[float, int]] = deque()

    def acquire(self, units: int) -> None:
        while (wait := self.try_acquire(units)) > 0:
            self._sleep(wait)

    def try_acquire(self, units: int) -> float:
        """Spend the units and return 0, or return how long to wait before asking again."""
        if self._limit <= 0:
            return 0.0
        with self._lock:
            now = self._clock()
            while self._spent and now - self._spent[0][0] >= _WINDOW_SECONDS:
                self._spent.popleft()
            used = sum(n for _, n in self._spent)
            # A batch larger than the whole limit still goes, on its own, rather than never.
            if not self._spent or used + units <= self._limit:
                self._spent.append((now, units))
                return 0.0
            return max(0.05, _WINDOW_SECONDS - (now - self._spent[0][0]))
