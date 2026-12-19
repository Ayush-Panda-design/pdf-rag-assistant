"""Job queue contract. Backed by a Postgres table now; Redis or similar can implement it later."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Job:
    job_id: str
    document_id: str
    kind: str
    attempts: int


class JobQueue(Protocol):
    def enqueue(self, *, document_id: str, kind: str) -> str: ...

    def claim_next(self) -> Job | None: ...

    def mark_done(self, job_id: str) -> None: ...

    def mark_failed(self, job_id: str, error: str) -> None: ...
