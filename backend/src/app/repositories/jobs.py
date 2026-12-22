"""Postgres-backed JobQueue using FOR UPDATE SKIP LOCKED so workers never take the same job."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.models import Document
from app.db.models import Job as JobRow
from app.jobs.ports import Job, JobLost


class PostgresJobQueue:
    def __init__(self, session: Session) -> None:
        self._session = session

    def enqueue(self, *, document_id: str, kind: str) -> str:
        row = JobRow(document_id=uuid.UUID(document_id), kind=kind, status="queued")
        self._session.add(row)
        self._session.flush()
        return str(row.id)

    def claim_next(
        self, *, max_pages: int | None = None, max_running_per_owner: int | None = None
    ) -> Job | None:
        """Take the oldest queued job. max_pages limits it to documents smaller than that (the
        interactive lane). max_running_per_owner skips people who already have that many jobs
        running, so one person's batch of uploads cannot take every worker; two workers
        claiming at the same instant can exceed it by one, which is acceptable for fairness."""
        query = (
            select(JobRow, Document.owner_id)
            .join(Document, Document.id == JobRow.document_id)
            .where(JobRow.status == "queued")
        )
        if max_pages is not None:
            query = query.where(func.coalesce(Document.page_count, 0) < max_pages)
        if max_running_per_owner is not None:
            busy = (
                select(Document.owner_id)
                .join(JobRow, JobRow.document_id == Document.id)
                .where(JobRow.status == "running")
                .group_by(Document.owner_id)
                .having(func.count() >= max_running_per_owner)
            )
            query = query.where(Document.owner_id.not_in(busy))
        found = self._session.execute(
            query.order_by(JobRow.created_at).limit(1).with_for_update(skip_locked=True, of=JobRow)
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

    def queued_count(self) -> int:
        return int(
            self._session.scalar(
                select(func.count()).select_from(JobRow).where(JobRow.status == "queued")
            )
            or 0
        )

    def queued_ahead(self, job_id: str) -> int:
        """Queued jobs older than this one: how many are processed before it, at most."""
        mine = select(JobRow.created_at).where(JobRow.id == uuid.UUID(job_id)).scalar_subquery()
        return int(
            self._session.scalar(
                select(func.count())
                .select_from(JobRow)
                .where(JobRow.status == "queued", JobRow.created_at < mine)
            )
            or 0
        )

    def _owned(self, job_id: str, attempt: int):  # type: ignore[no-untyped-def]
        # The attempt number is the fencing token: claiming a job increments it, so a worker
        # whose job was recovered and claimed again holds an old number and matches nothing.
        return (
            JobRow.id == uuid.UUID(job_id),
            JobRow.status == "running",
            JobRow.attempts == attempt,
        )

    def hold(self, job_id: str, *, attempt: int) -> None:
        found = self._session.scalar(
            select(JobRow.id).where(*self._owned(job_id, attempt)).with_for_update()
        )
        if found is None:
            raise JobLost(job_id)

    def heartbeat(self, job_id: str, *, attempt: int) -> bool:
        """Show the job is still being worked on, so recovery does not take it from a live
        worker. Long documents run far longer than JOB_STALE_SECONDS."""
        result = self._session.execute(
            update(JobRow).where(*self._owned(job_id, attempt)).values(locked_at=func.now())
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    def _fenced(self, job_id: str, attempt: int, **values: object) -> None:
        result = self._session.execute(
            update(JobRow).where(*self._owned(job_id, attempt)).values(**values)
        )
        if not result.rowcount:  # type: ignore[attr-defined]
            raise JobLost(job_id)

    def mark_done(
        self, job_id: str, *, attempt: int, timings: dict[str, float] | None = None
    ) -> None:
        self._fenced(
            job_id,
            attempt,
            status="done",
            finished_at=func.now(),
            timings=timings,
            last_error=None,
        )

    def mark_failed(self, job_id: str, error: str, *, attempt: int) -> None:
        self._fenced(job_id, attempt, status="failed", finished_at=func.now(), last_error=error)

    def release(self, job_id: str, error: str, *, attempt: int) -> None:
        self._fenced(job_id, attempt, status="queued", locked_at=None, last_error=error)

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
