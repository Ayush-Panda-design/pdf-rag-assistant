"""Background work: processes ingestion jobs, delivers outbox events, and tidies up.

Jobs run in two lanes so a 500-page rulebook cannot hold up someone's ten-page letter:
interactive threads take only documents below a page threshold, bulk threads take anything.
One thread also does the maintenance (recovery, outbox delivery, housekeeping).
"""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.repositories.idempotency import IdempotencyRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.outbox import OutboxRepository
from app.services.ingestion import IngestionProcessor
from app.services.outbox_relay import OutboxRelay
from app.services.storage_cleanup import StorageReconciler

logger = logging.getLogger("app.worker")

_RECOVERY_INTERVAL_SECONDS = 60


@dataclass(frozen=True)
class Lane:
    name: str
    max_pages: int | None  # None: any document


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
        interactive_threads: int = 1,
        bulk_threads: int = 0,
        bulk_min_pages: int = 100,
        max_running_per_owner: int | None = None,
        reconciler: StorageReconciler | None = None,
        reconcile_hours: float = 0,
    ) -> None:
        self._reconciler = reconciler
        self._reconcile_seconds = reconcile_hours * 3600
        self._last_reconcile: float | None = None
        self._session_factory = session_factory
        self._processor = processor
        self._poll = poll_seconds
        self._stale = stale_seconds
        self._max_attempts = max_attempts
        self._relay = relay
        self._retention_days = outbox_retention_days
        self._max_per_owner = max_running_per_owner
        self.lanes: list[Lane] = [
            Lane(f"interactive-{n + 1}", bulk_min_pages if bulk_threads else None)
            for n in range(interactive_threads)
        ] + [Lane(f"bulk-{n + 1}", None) for n in range(bulk_threads)]
        # Refresh a running job's lock well before it would count as stale.
        self._heartbeat_seconds = max(1.0, stale_seconds / 4)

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
        self._reconcile_if_due()

    def _reconcile_if_due(self) -> None:
        if self._reconciler is None or not self._reconcile_seconds:
            return
        now = time.monotonic()
        if self._last_reconcile is None:
            self._last_reconcile = now  # not at startup: give in-flight uploads time to commit
            return
        if now - self._last_reconcile < self._reconcile_seconds:
            return
        self._last_reconcile = now
        try:
            self._reconciler.run(delete=True)
        except Exception:
            logger.exception("storage_reconcile_failed")

    def run_once(self, lane: Lane | None = None) -> bool:
        """Process one job if any is queued (in the lane, if given). Returns whether one ran."""
        with self._session_factory() as session:
            job = PostgresJobQueue(session).claim_next(
                max_pages=lane.max_pages if lane else None,
                max_running_per_owner=self._max_per_owner,
            )
            session.commit()
        if job is None:
            return False
        with self._heartbeat(job.job_id, job.attempts):
            self._processor.process(job)
        return True

    @contextmanager
    def _heartbeat(self, job_id: str, attempt: int) -> Iterator[None]:
        done = threading.Event()

        def beat() -> None:
            while not done.wait(self._heartbeat_seconds):
                try:
                    with self._session_factory() as session:
                        owned = PostgresJobQueue(session).heartbeat(job_id, attempt=attempt)
                        session.commit()
                except Exception:
                    logger.warning("job_heartbeat_failed", extra={"ctx": {"job_id": job_id}})
                    continue
                if not owned:
                    # Taken over by a newer attempt; this worker's writes will be refused.
                    logger.warning(
                        "job_heartbeat_lost", extra={"ctx": {"job_id": job_id, "attempt": attempt}}
                    )
                    return

        thread = threading.Thread(target=beat, name=f"heartbeat-{job_id[:8]}", daemon=True)
        thread.start()
        try:
            yield
        finally:
            done.set()
            thread.join(timeout=5)

    def deliver_once(self) -> int:
        """Deliver one batch of outbox events, if a relay is configured."""
        return self._relay.run_once() if self._relay is not None else 0

    def run_forever(
        self, stop: threading.Event, lane: Lane | None = None, *, maintenance: bool = True
    ) -> None:
        last_recovery = 0.0
        while not stop.is_set():
            try:
                busy = False
                if maintenance:
                    if time.monotonic() - last_recovery > _RECOVERY_INTERVAL_SECONDS:
                        self.recover()
                        self.housekeeping()
                        last_recovery = time.monotonic()
                    busy = self.deliver_once() > 0
                busy = self.run_once(lane) or busy
                if busy:
                    continue
            except Exception:
                logger.exception("worker_loop_error")
            stop.wait(self._poll)

    def start(self, stop: threading.Event) -> list[threading.Thread]:
        """Start one thread per lane; the first also does the maintenance."""
        threads = [
            threading.Thread(
                target=self.run_forever,
                args=(stop, lane),
                kwargs={"maintenance": index == 0},
                name=f"worker-{lane.name}",
            )
            for index, lane in enumerate(self.lanes)
        ]
        for thread in threads:
            thread.start()
        return threads
