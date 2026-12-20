"""Storage for the rate-limit counters."""

from datetime import datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.db.models import RateEvent


class RateEventRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock(self, name: str) -> None:
        """Held until the transaction ends, so concurrent requests of one person queue up."""
        self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": name}
        )

    def count_since(self, *, key: str, bucket: str, since: datetime) -> tuple[int, datetime | None]:
        used, oldest = self._session.execute(
            select(func.count(RateEvent.id), func.min(RateEvent.created_at)).where(
                RateEvent.key == key, RateEvent.bucket == bucket, RateEvent.created_at > since
            )
        ).one()
        return int(used), oldest

    def add(self, *, key: str, bucket: str, at: datetime) -> None:
        self._session.add(RateEvent(key=key, bucket=bucket, created_at=at))

    def delete_before(self, *, key: str, bucket: str, cutoff: datetime) -> None:
        self._session.execute(
            delete(RateEvent).where(
                RateEvent.key == key, RateEvent.bucket == bucket, RateEvent.created_at <= cutoff
            )
        )
