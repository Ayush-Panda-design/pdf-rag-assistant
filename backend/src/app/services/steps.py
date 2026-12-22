"""Runs a job's steps with checkpoints, so a retried or resumed job skips finished steps.

A step's output is written under a key of its attempt (workflow.steps.output_key) before the
step is marked done, so a done step always has one. If a checkpoint is missing (storage was
cleared), the step simply runs again. Every database write first checks that this attempt
still owns the job (JobQueue.hold), so a worker that lost its job raises JobLost and stops
instead of changing rows another worker now owns.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from sqlalchemy.orm import Session

from app.core.errors import StorageUnavailable
from app.jobs.ports import JobLost
from app.repositories.job_steps import JobStepRepository
from app.repositories.jobs import PostgresJobQueue
from app.storage.ports import FileStorage
from app.workflow.steps import job_prefix, output_key

logger = logging.getLogger("app.steps")


class StepRunner:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        storage: FileStorage,
        job_id: str,
        attempt: int,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._job_id = job_id
        self._attempt = attempt
        self.skipped: list[str] = []

    def run[T](
        self,
        step: str,
        compute: Callable[[], T],
        *,
        encode: Callable[[T], bytes],
        decode: Callable[[bytes], T],
        timing: Callable[[str], AbstractContextManager[object]] | None = None,
    ) -> T:
        saved = self._load(step, decode)
        if saved is not None:
            self.skipped.append(step)
            return saved[0]

        with self._session_factory() as session:
            PostgresJobQueue(session).hold(self._job_id, attempt=self._attempt)
            JobStepRepository(session).start(job_id=self._job_id, step=step)
            session.commit()
        try:
            with timing(step) if timing is not None else nullcontext():
                value = compute()
        except Exception as exc:
            self._record_failure(step, exc)
            raise

        key = output_key(self._job_id, step, self._attempt)
        self._storage.write_bytes(key, encode(value))
        with self._session_factory() as session:
            PostgresJobQueue(session).hold(self._job_id, attempt=self._attempt)
            JobStepRepository(session).finish(job_id=self._job_id, step=step, output_key=key)
            session.commit()
        return value

    def discard_outputs(self) -> None:
        """Delete the checkpoints once the job has finished, either way. Best effort."""
        try:
            self._storage.delete_prefix(job_prefix(self._job_id))
        except (OSError, StorageUnavailable):
            # Logged, not raised: the job's outcome is already recorded, and the storage
            # reconciliation sweep removes checkpoints of finished jobs.
            logger.warning("job_checkpoints_not_removed", extra={"ctx": {"job_id": self._job_id}})

    def _load[T](self, step: str, decode: Callable[[bytes], T]) -> tuple[T] | None:
        with self._session_factory() as session:
            key = JobStepRepository(session).done_output(job_id=self._job_id, step=step)
        if key is None:
            return None
        try:
            return (decode(self._storage.read_bytes(key)),)
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning(
                "job_checkpoint_unreadable", extra={"ctx": {"job_id": self._job_id, "step": step}}
            )
            with self._session_factory() as session:
                PostgresJobQueue(session).hold(self._job_id, attempt=self._attempt)
                JobStepRepository(session).forget(job_id=self._job_id, step=step)
                session.commit()
            return None

    def _record_failure(self, step: str, exc: Exception) -> None:
        message = getattr(exc, "message", None) or type(exc).__name__
        with self._session_factory() as session:
            try:
                PostgresJobQueue(session).hold(self._job_id, attempt=self._attempt)
            except JobLost:
                return  # the step's row belongs to the newer attempt now
            JobStepRepository(session).fail(job_id=self._job_id, step=step, error=str(message))
            session.commit()
