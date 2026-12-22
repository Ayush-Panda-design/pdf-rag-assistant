"""The transactional outbox. Flushes but never commits: the caller owns the transaction.

`emit` must run in the same transaction as the change it reports, so the event exists if and
only if the change committed.
"""

import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import OutboxConsumed, OutboxEvent
from app.workflow.events import Event


def _seconds(value: float) -> Any:
    return func.make_interval(0, 0, 0, 0, 0, 0, value)


def _event(row: OutboxEvent) -> Event:
    return Event(
        event_id=row.event_id,
        kind=row.kind,
        aggregate_type=row.aggregate_type,
        aggregate_id=row.aggregate_id,
        aggregate_seq=row.aggregate_seq,
        payload=dict(row.payload),
        attempts=row.attempts,
    )


class OutboxRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def emit(
        self,
        *,
        kind: str,
        aggregate_type: str,
        aggregate_id: str,
        aggregate_seq: int = 0,
        payload: dict[str, Any] | None = None,
    ) -> uuid.UUID:
        event_id = uuid.uuid4()  # made here, inside the writing transaction
        self._session.add(
            OutboxEvent(
                event_id=event_id,
                kind=kind,
                aggregate_type=aggregate_type,
                aggregate_id=aggregate_id,
                aggregate_seq=aggregate_seq,
                payload=payload or {},
            )
        )
        self._session.flush()
        return event_id

    def claim_due(self, *, limit: int, lease_seconds: float) -> list[Event]:
        """Take due events for delivery. Each claimed event is pushed `lease_seconds` into the
        future, so a relay that dies mid-delivery leaves it to be delivered again later."""
        rows = self._session.scalars(
            select(OutboxEvent)
            .where(
                OutboxEvent.delivered_at.is_(None),
                OutboxEvent.dead_at.is_(None),
                OutboxEvent.available_at <= func.now(),
            )
            .order_by(OutboxEvent.available_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        for row in rows:
            row.attempts += 1
            row.available_at = func.now() + _seconds(lease_seconds)
        self._session.flush()
        return [_event(row) for row in rows]

    def mark_consumed(self, *, consumer: str, event_id: uuid.UUID) -> bool:
        """Record that a consumer applied an event. False if it already had: skip the effect."""
        inserted = self._session.execute(
            insert(OutboxConsumed)
            .values(consumer=consumer, event_id=event_id)
            .on_conflict_do_nothing()
            .returning(OutboxConsumed.event_id)
        ).first()
        return inserted is not None

    def mark_delivered(self, event_id: uuid.UUID) -> None:
        self._session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.event_id == event_id)
            .values(delivered_at=func.now(), last_error=None)
        )

    def mark_failed(
        self, *, event_id: uuid.UUID, error: str, max_attempts: int, retry_in_seconds: float
    ) -> bool:
        """Schedule another attempt, or dead-letter the event. Returns whether it is now dead."""
        row = self._session.get(OutboxEvent, event_id, with_for_update=True)
        if row is None:
            return False
        row.last_error = error[:500]
        dead = row.attempts >= max_attempts
        if dead:
            row.dead_at = func.now()
        else:
            row.available_at = func.now() + _seconds(retry_in_seconds)
        self._session.flush()
        return dead

    def dead(self, *, limit: int = 100) -> list[OutboxEvent]:
        return list(
            self._session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.dead_at.is_not(None), OutboxEvent.delivered_at.is_(None))
                .order_by(OutboxEvent.dead_at)
                .limit(limit)
            )
        )

    def requeue(self, event_id: uuid.UUID | None = None) -> int:
        """Return dead events (one, or all) to delivery. Safe because consumers deduplicate."""
        statement = update(OutboxEvent).where(
            OutboxEvent.dead_at.is_not(None), OutboxEvent.delivered_at.is_(None)
        )
        if event_id is not None:
            statement = statement.where(OutboxEvent.event_id == event_id)
        result = self._session.execute(
            statement.values(dead_at=None, attempts=0, available_at=func.now())
        )
        return int(getattr(result, "rowcount", 0) or 0)

    def purge(self, *, older_than_days: int) -> int:
        """Delete delivered events, and dedup records old enough that no redelivery can come."""
        cutoff: Any = func.now() - func.make_interval(0, 0, 0, older_than_days)
        events = self._session.execute(delete(OutboxEvent).where(OutboxEvent.delivered_at < cutoff))
        # A dedup record may go only once its event is gone: a dead event can be requeued at any
        # time, and its consumers that already applied it must still skip it.
        self._session.execute(
            delete(OutboxConsumed).where(
                OutboxConsumed.consumed_at < cutoff,
                ~select(OutboxEvent.event_id)
                .where(OutboxEvent.event_id == OutboxConsumed.event_id)
                .exists(),
            )
        )
        return int(getattr(events, "rowcount", 0) or 0)

    def get(self, event_id: uuid.UUID) -> OutboxEvent | None:
        return self._session.get(OutboxEvent, event_id)
