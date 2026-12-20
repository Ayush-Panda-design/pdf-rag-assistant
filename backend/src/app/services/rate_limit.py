"""Sliding-window limits kept in Postgres, so every API process shares the same counts."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.errors import RateLimited
from app.repositories.rate_events import RateEventRepository


@dataclass(frozen=True)
class Limit:
    """At most `limit` events for `key` within `window_seconds`. `label` is shown to people."""

    key: str
    bucket: str
    limit: int
    window_seconds: int
    label: str = ""


@dataclass(frozen=True)
class Usage:
    used: int
    limit: int
    window_seconds: int
    resets_in_seconds: int  # 0 when nothing is counted right now


def _utcnow() -> datetime:
    return datetime.now(UTC)


class RateLimiter:
    def __init__(self, session: Session, *, now: Callable[[], datetime] = _utcnow) -> None:
        self._session = session
        self._events = RateEventRepository(session)
        self._now = now

    def usage(self, limit: Limit) -> Usage:
        now = self._now()
        since = now - timedelta(seconds=limit.window_seconds)
        used, oldest = self._events.count_since(key=limit.key, bucket=limit.bucket, since=since)
        resets = 0
        if used and oldest is not None:
            resets = max(1, math.ceil((oldest - since).total_seconds()))
        return Usage(used, limit.limit, limit.window_seconds, resets)

    def check(self, limits: Sequence[Limit]) -> None:
        """Raise RateLimited, naming the limit that will free up last, when any is used up."""
        blocked: list[tuple[Limit, Usage]] = []
        for limit in limits:
            usage = self.usage(limit)
            if usage.used >= limit.limit:
                blocked.append((limit, usage))
        if blocked:
            limit, usage = max(blocked, key=lambda pair: pair[1].resets_in_seconds)
            raise RateLimited(
                retry_after_seconds=usage.resets_in_seconds, limit=limit.label or limit.bucket
            )

    def record(self, limits: Sequence[Limit]) -> None:
        now = self._now()
        for limit in limits:
            self._events.add(key=limit.key, bucket=limit.bucket, at=now)
            # Rows older than the window can never count again, so tidy them as we go.
            self._events.delete_before(
                key=limit.key,
                bucket=limit.bucket,
                cutoff=now - timedelta(seconds=limit.window_seconds),
            )
        self._session.commit()

    def consume(self, limits: Sequence[Limit]) -> None:
        """Check every limit, then count one event against each. Nothing is counted on refusal."""
        for key in sorted({f"{limit.key}|{limit.bucket}" for limit in limits}):
            # Serialises concurrent requests of one user so two cannot both take the last slot.
            self._events.lock(key)
        try:
            self.check(limits)
        except RateLimited:
            self._session.rollback()
            raise
        self.record(limits)
