"""Delivers outbox events to their consumers: at least once, effectively once.

Each claimed event is handed to every consumer of its kind. A consumer's effect and its dedup
record `(consumer, event_id)` commit in one transaction, so a redelivered event is skipped by a
consumer that already applied it. The event is marked delivered only after every consumer has
succeeded; a failure schedules another attempt with backoff, and after `max_attempts` the event
is dead-lettered (list and requeue them with `python -m app.cli outbox ...`).
"""

import logging
from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.repositories.outbox import OutboxRepository
from app.workflow.events import Consumer, Event

logger = logging.getLogger("app.outbox")


def retry_delay(attempts: int, *, base: float = 5.0, ceiling: float = 600.0) -> float:
    """Seconds before the next delivery attempt: 5, 10, 20, ... up to ten minutes."""
    return float(min(ceiling, base * (2 ** max(0, attempts - 1))))


class OutboxRelay:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        consumers: Sequence[Consumer] = (),
        max_attempts: int,
        batch_size: int = 20,
        lease_seconds: float = 60.0,
    ) -> None:
        self._session_factory = session_factory
        self._consumers = list(consumers)
        self._max_attempts = max_attempts
        self._batch = batch_size
        self._lease = lease_seconds

    def run_once(self) -> int:
        """Deliver one batch of due events. Returns how many were handled (either way)."""
        with self._session_factory() as session:
            events = OutboxRepository(session).claim_due(
                limit=self._batch, lease_seconds=self._lease
            )
            session.commit()
        for event in events:
            self._deliver(event)
        return len(events)

    def _deliver(self, event: Event) -> None:
        try:
            for consumer in self._consumers:
                if event.kind in consumer.kinds:
                    self._apply(consumer, event)
        except Exception as exc:
            self._failed(event, exc)
            return
        with self._session_factory() as session:
            OutboxRepository(session).mark_delivered(event.event_id)
            session.commit()

    def _apply(self, consumer: Consumer, event: Event) -> None:
        with self._session_factory() as session:
            if OutboxRepository(session).mark_consumed(
                consumer=consumer.name, event_id=event.event_id
            ):
                consumer.handle(session, event)
            session.commit()

    def _failed(self, event: Event, exc: Exception) -> None:
        error = f"{type(exc).__name__}: {exc}"
        with self._session_factory() as session:
            dead = OutboxRepository(session).mark_failed(
                event_id=event.event_id,
                error=error,
                max_attempts=self._max_attempts,
                retry_in_seconds=retry_delay(event.attempts),
            )
            session.commit()
        log = logger.error if dead else logger.warning
        log(
            "outbox_dead_letter" if dead else "outbox_retry",
            extra={
                "ctx": {
                    "event_id": str(event.event_id),
                    "kind": event.kind,
                    "attempts": event.attempts,
                    "error": error[:200],
                }
            },
        )
