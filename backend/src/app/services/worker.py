"""Background loop that claims and processes ingestion jobs."""

import logging
import threading
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.repositories.jobs import PostgresJobQueue
from app.services.ingestion import IngestionProcessor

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
    ) -> None:
        self._session_factory = session_factory
        self._processor = processor
        self._poll = poll_seconds
        self._stale = stale_seconds
        self._max_attempts = max_attempts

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

    def run_once(self) -> bool:
        """Process one job if any is queued. Returns whether a job was handled."""
        with self._session_factory() as session:
            job = PostgresJobQueue(session).claim_next()
            session.commit()
        if job is None:
            return False
        self._processor.process(job)
        return True

    def run_forever(self, stop: threading.Event) -> None:
        last_recovery = 0.0
        while not stop.is_set():
            try:
                if time.monotonic() - last_recovery > _RECOVERY_INTERVAL_SECONDS:
                    self.recover()
                    last_recovery = time.monotonic()
                if self.run_once():
                    continue
            except Exception:
                logger.exception("worker_loop_error")
            stop.wait(self._poll)
