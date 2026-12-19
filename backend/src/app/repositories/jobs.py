"""Postgres-backed JobQueue using FOR UPDATE SKIP LOCKED so workers never take the same job."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import Document
from app.db.models import Job as JobRow
from app.jobs.ports import Job


class PostgresJobQueue:
    def __init__(self, session: Session) -> None:
        self._session = session

    def enqueue(self, *, document_id: str, kind: str) -> str:
        row = JobRow(document_id=uuid.UUID(document_id), kind=kind, status="queued")
        self._session.add(row)
        self._session.flush()
        return str(row.id)

    def claim_next(self) -> Job | None:
        found = self._session.execute(
            select(JobRow, Document.owner_id)
            .join(Document, Document.id == JobRow.document_id)
            .where(JobRow.status == "queued")
            .order_by(JobRow.created_at)
            .limit(1)
            .with_for_update(skip_locked=True, of=JobRow)
        ).first()
        if found is None:
            return None
        row, owner_id = found
        row.status = "running"
        row.attempts += 1
        row.locked_at = func.now()
        self._session.flush()
        return Job(
            job_id=str(row.id),
            document_id=str(row.document_id),
            owner_id=owner_id,
            kind=row.kind,
            attempts=row.attempts,
        )

    def mark_done(self, job_id: str, *, timings: dict[str, float] | None = None) -> None:
        self._session.execute(
            update(JobRow)
            .where(JobRow.id == uuid.UUID(job_id))
            .values(status="done", finished_at=func.now(), timings=timings, last_error=None)
        )

    def mark_failed(self, job_id: str, error: str) -> None:
        self._session.execute(
            update(JobRow)
            .where(JobRow.id == uuid.UUID(job_id))
            .values(status="failed", finished_at=func.now(), last_error=error)
        )

    def release(self, job_id: str, error: str) -> None:
        self._session.execute(
            update(JobRow)
            .where(JobRow.id == uuid.UUID(job_id))
            .values(status="queued", locked_at=None, last_error=error)
        )

    def recover_stale(self, *, older_than_seconds: int, max_attempts: int) -> int:
        stale = self._session.scalars(
            select(JobRow)
            .where(
                JobRow.status == "running",
                JobRow.locked_at
                < func.now() - func.make_interval(0, 0, 0, 0, 0, 0, older_than_seconds),
            )
            .with_for_update(skip_locked=True)
        ).all()
        for row in stale:
            if row.attempts >= max_attempts:
                row.status = "failed"
                row.finished_at = func.now()
                row.last_error = "Processing did not complete."
                self._session.execute(
                    update(Document)
                    .where(Document.id == row.document_id)
                    .values(status="failed", error="Processing did not complete.")
                )
            else:
                row.status = "queued"
                row.locked_at = None
                row.last_error = "Recovered after an interrupted run."
        self._session.flush()
        return len(stale)
