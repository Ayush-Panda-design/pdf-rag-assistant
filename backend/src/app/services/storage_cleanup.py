"""Keeping stored files in step with the database.

Two mechanisms, from fast to thorough:

- StorageCleanup, an outbox consumer: removes the file of each deleted document. A failure is
  retried by the relay with backoff, then dead-lettered (`python -m app.cli outbox dead`).
- StorageReconciler, a periodic sweep: lists the store and removes objects that no document or
  unfinished job refers to (a file stored by an upload whose transaction then failed, or a dead
  letter nobody requeued). Only keys of the shapes this application writes are touched, only
  after a grace period (an upload in progress has stored its file before it commits), and a
  sweep that would remove more than half of the documents' files stops, because that means the
  database or the bucket setting is wrong, not that the files are orphans.
"""

import logging
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.repositories.storage_refs import StorageReferenceRepository
from app.storage.ports import FileStorage, StoredObject
from app.workflow.events import DOCUMENT_DELETED, Event

logger = logging.getLogger("app.storage")

_DOCUMENT_KEY = re.compile(r"^[0-9a-f]{16}/[0-9a-f-]{36}\.pdf$")
# jobs/<job id>/<attempt>/<step>.json (and jobs/<job id>/<step>.json, written before attempts
# were part of the key).
_CHECKPOINT_KEY = re.compile(r"^jobs/([0-9a-f-]{36})/(?:[0-9]+/)?[a-z0-9_]+\.json$")
_BATCH = 500


class StorageCleanup:
    name = "storage_cleanup"
    kinds = frozenset({DOCUMENT_DELETED})

    def __init__(self, storage: FileStorage) -> None:
        self._storage = storage

    def handle(self, session: Session, event: Event) -> None:
        key = event.payload.get("storage_key")
        if isinstance(key, str) and key:
            self._storage.delete(key)  # deleting a missing key succeeds, so repeats are safe


@dataclass
class ReconcileReport:
    scanned: int = 0
    documents: int = 0
    orphans: list[str] = field(default_factory=list)
    recent: int = 0  # unreferenced but inside the grace period
    unknown: int = 0  # keys this application did not write; never touched
    deleted: int = 0
    refused: bool = False  # too many orphans to be believable; nothing deleted


class StorageReconciler:
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        storage: FileStorage,
        grace_hours: float,
        max_orphan_share: float = 0.5,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._grace = timedelta(hours=grace_hours)
        self._max_share = max_orphan_share

    def run(self, *, delete: bool, force: bool = False) -> ReconcileReport:
        report = ReconcileReport()
        cutoff = datetime.now(UTC) - self._grace
        for batch in _batches(self._storage.list_keys()):
            report.scanned += len(batch)
            known = [o for o in batch if _DOCUMENT_KEY.match(o.key) or _CHECKPOINT_KEY.match(o.key)]
            report.unknown += len(batch) - len(known)
            report.documents += sum(1 for o in known if _DOCUMENT_KEY.match(o.key))
            referenced = self._referenced(known)
            for item in known:
                if item.key in referenced:
                    continue
                if item.modified > cutoff:
                    report.recent += 1
                else:
                    report.orphans.append(item.key)

        document_orphans = sum(1 for k in report.orphans if _DOCUMENT_KEY.match(k))
        if (
            not force
            and document_orphans > 10
            and document_orphans > self._max_share * report.documents
        ):
            report.refused = True
            logger.error(
                "storage_reconcile_refused",
                extra={"ctx": {"orphans": document_orphans, "documents": report.documents}},
            )
            return report
        if delete:
            for key in report.orphans:
                self._storage.delete(key)
                report.deleted += 1
        if report.orphans:
            logger.warning(
                "storage_orphans",
                extra={"ctx": {"orphans": len(report.orphans), "deleted": report.deleted}},
            )
        return report

    def _referenced(self, objects: list[StoredObject]) -> set[str]:
        document_keys = [o.key for o in objects if _DOCUMENT_KEY.match(o.key)]
        job_ids: dict[uuid.UUID, list[str]] = {}
        for o in objects:
            if match := _CHECKPOINT_KEY.match(o.key):
                try:
                    job_ids.setdefault(uuid.UUID(match.group(1)), []).append(o.key)
                except ValueError:
                    continue
        with self._session_factory() as session:
            refs = StorageReferenceRepository(session)
            referenced = refs.document_keys_in_use(document_keys)
            for job_id in refs.unfinished_jobs(list(job_ids)):
                referenced.update(job_ids[job_id])
        return referenced


def _batches(items: Iterator[StoredObject]) -> Iterator[list[StoredObject]]:
    batch: list[StoredObject] = []
    for item in items:
        batch.append(item)
        if len(batch) >= _BATCH:
            yield batch
            batch = []
    if batch:
        yield batch
