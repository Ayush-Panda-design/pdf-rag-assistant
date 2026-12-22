"""Job queue contract. Backed by a Postgres table now; Redis or similar can implement it later.

Implementations flush but never commit: the caller owns the transaction boundary.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Job:
    job_id: str
    document_id: str
    owner_id: str
    kind: str
    attempts: int


class JobQueue(Protocol):
    def enqueue(self, *, document_id: str, kind: str) -> str: ...

    def claim_next(
        self, *, max_pages: int | None = None, max_running_per_owner: int | None = None
    ) -> Job | None:
        """Atomically take one queued job (marking it running) or return None."""
        ...

    def queued_count(self) -> int: ...

    def queued_ahead(self, job_id: str) -> int: ...

    def heartbeat(self, job_id: str) -> None:
        """Refresh a running job's lock time so it is not recovered as stale."""
        ...

    def mark_done(self, job_id: str, *, timings: dict[str, float] | None = None) -> None: ...

    def mark_failed(self, job_id: str, error: str) -> None: ...

    def release(self, job_id: str, error: str) -> None:
        """Return a running job to the queue for another attempt."""
        ...

    def recover_stale(self, *, older_than_seconds: int, max_attempts: int) -> int:
        """Requeue (or fail, once attempts are exhausted) jobs left running by a dead worker."""
        ...
