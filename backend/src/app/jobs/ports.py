"""Job queue contract. Backed by a Postgres table now; Redis or similar can implement it later.

Implementations flush but never commit: the caller owns the transaction boundary.
"""

from dataclasses import dataclass
from typing import Protocol


class JobLost(Exception):
    """This worker no longer owns the job: it was recovered as stale and claimed again (a new
    attempt), or finished by another worker. The holder must stop without writing anything."""


@dataclass(frozen=True)
class Job:
    job_id: str
    document_id: str
    owner_id: str
    kind: str
    attempts: int


@dataclass(frozen=True)
class JobProgress:
    done: int
    total: int  # 0: not known yet, or a short document that is done in one go
    paused: bool


class JobQueue(Protocol):
    def enqueue(self, *, document_id: str, kind: str) -> str: ...

    def claim_next(
        self, *, max_pages: int | None = None, max_running_per_owner: int | None = None
    ) -> Job | None:
        """Atomically take one queued job (marking it running) or return None."""
        ...

    def queued_count(self) -> int: ...

    def queued_ahead(self, job_id: str) -> int: ...

    def hold(self, job_id: str, *, attempt: int) -> None:
        """Lock the job row for this transaction if this attempt still owns it; else JobLost.
        Every write a worker makes about its job goes through this check (a fencing token)."""
        ...

    def heartbeat(self, job_id: str, *, attempt: int) -> bool:
        """Refresh a running job's lock time; False if this attempt no longer owns it."""
        ...

    def mark_done(
        self, job_id: str, *, attempt: int, timings: dict[str, float] | None = None
    ) -> None: ...

    def mark_failed(self, job_id: str, error: str, *, attempt: int) -> None: ...

    def release(self, job_id: str, error: str, *, attempt: int) -> None:
        """Return a running job to the queue for another attempt."""
        ...

    def pause(self, job_id: str, error: str, *, attempt: int, seconds: int) -> None:
        """Return a running job to the queue, not to be claimed for this long. Unlike release,
        it does not count as a failed try."""
        ...

    def record_progress(self, job_id: str, *, attempt: int, done: int, total: int) -> None:
        """Note that part of a long job was saved; earlier failed tries no longer count."""
        ...

    def recover_stale(self, *, older_than_seconds: int, max_attempts: int) -> int:
        """Requeue (or fail, once attempts are exhausted) jobs left running by a dead worker."""
        ...
