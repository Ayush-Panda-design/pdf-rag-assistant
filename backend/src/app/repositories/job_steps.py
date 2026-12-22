"""Checkpoint rows for job steps. Flushes but never commits: the caller owns the transaction."""

import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import JobStep


class JobStepRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def done_output(self, *, job_id: str, step: str) -> str | None:
        """The output key of a step that finished, or None if it has not."""
        return self._session.scalar(
            select(JobStep.output_key).where(
                JobStep.job_id == uuid.UUID(job_id),
                JobStep.step == step,
                JobStep.status == "done",
            )
        )

    def start(self, *, job_id: str, step: str) -> None:
        values = {"status": "running", "error": None, "started_at": func.now()}
        self._session.execute(
            insert(JobStep)
            .values(job_id=uuid.UUID(job_id), step=step, attempts=1, **values)
            .on_conflict_do_update(
                index_elements=[JobStep.job_id, JobStep.step],
                set_={**values, "attempts": JobStep.attempts + 1, "finished_at": None},
            )
        )

    def finish(self, *, job_id: str, step: str, output_key: str) -> None:
        self._session.execute(
            update(JobStep)
            .where(JobStep.job_id == uuid.UUID(job_id), JobStep.step == step)
            .values(status="done", output_key=output_key, finished_at=func.now())
        )

    def fail(self, *, job_id: str, step: str, error: str) -> None:
        self._session.execute(
            update(JobStep)
            .where(JobStep.job_id == uuid.UUID(job_id), JobStep.step == step)
            .values(status="failed", error=error, finished_at=func.now())
        )

    def forget(self, *, job_id: str, step: str) -> None:
        """Mark a step not done (its checkpoint was lost), so it runs again."""
        self._session.execute(
            update(JobStep)
            .where(JobStep.job_id == uuid.UUID(job_id), JobStep.step == step)
            .values(status="failed", error="Checkpoint missing.", output_key=None)
        )

    def for_job(self, job_id: str) -> list[JobStep]:
        return list(
            self._session.scalars(
                select(JobStep)
                .where(JobStep.job_id == uuid.UUID(job_id))
                .order_by(JobStep.started_at)
            )
        )
