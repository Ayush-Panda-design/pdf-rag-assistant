"""Which stored objects the database still refers to (for storage reconciliation)."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Document
from app.db.models import Job as JobRow


class StorageReferenceRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def document_keys_in_use(self, keys: Sequence[str]) -> set[str]:
        if not keys:
            return set()
        rows = self._session.scalars(
            select(Document.storage_key).where(Document.storage_key.in_(list(keys)))
        )
        return {k for k in rows if k}

    def unfinished_jobs(self, job_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
        """Jobs still queued or running, whose checkpoints are needed."""
        if not job_ids:
            return set()
        return set(
            self._session.scalars(
                select(JobRow.id).where(
                    JobRow.id.in_(list(job_ids)), JobRow.status.in_(["queued", "running"])
                )
            )
        )
