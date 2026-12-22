"""Background loop: processes ingestion jobs, delivers outbox events, and tidies up."""

import logging
import threading
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.repositories.idempotency import IdempotencyRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.outbox import OutboxRepository
from app.services.ingestion import IngestionProcessor
from app.services.outbox_relay import OutboxRelay

logger = logging.getLogger("app.worker")

_RECOVERY_INTERVAL_SECONDS = 60


class IngestionWorker:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        processor: IngestionProcessor,
        poll_seconds: float,
        stale_seconds: int,
        max_attempts: int,
        relay: OutboxRelay | None = None,
        outbox_retention_days: int = 7,
    ) -> None:
        self._session_factory = session_factory
        self._processor = processor
        self._poll = poll_seconds
        self._stale = stale_seconds
        self._max_attempts = max_attempts
        self._relay = relay
        self._retention_days = outbox_retention_days

    def recover(self) -> int:
        """Requeue jobs a crashed worker left in 'running'. Called at startup and periodically."""
        with self._session_factory() as session:
            count = PostgresJobQueue(session).recover_stale(
                older_than_seconds=self._stale, max_attempts=self._max_attempts
            )
            session.commit()
        if count:
            logger.warning("jobs_recovered", extra={"ctx": {"count": count}})
        return count

    def housekeeping(self) -> None:
        """Delete delivered outbox events and expired idempotency keys."""
        with self._session_factory() as session:
            events = OutboxRepository(session).purge(older_than_days=self._retention_days)
            keys = IdempotencyRepository(session).purge_expired()
            session.commit()
        if events or keys:
            logger.info("housekeeping", extra={"ctx": {"events": events, "keys": keys}})

    def run_once(self) -> bool:
        """Process one job if any is queued. Returns whether a job was handled."""
        with self._session_factory() as session:
            job = PostgresJobQueue(session).claim_next()
            session.commit()
        if job is None:
            return False
        self._processor.process(job)
        return True

    def deliver_once(self) -> int:
        """Deliver one batch of outbox events, if a relay is configured."""
        return self._relay.run_once() if self._relay is not None else 0

    def run_forever(self, stop: threading.Event) -> None:
        last_recovery = 0.0
        while not stop.is_set():
            try:
                if time.monotonic() - last_recovery > _RECOVERY_INTERVAL_SECONDS:
                    self.recover()
                    self.housekeeping()
                    last_recovery = time.monotonic()
                handled = self.run_once()
                delivered = self.deliver_once()
                if handled or delivered:
                    continue
            except Exception:
                logger.exception("worker_loop_error")
            stop.wait(self._poll)
