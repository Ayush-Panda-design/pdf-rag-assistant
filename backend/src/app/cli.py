"""Management commands. Run with: python -m app.cli <command>

  outbox dead                 list dead-lettered outbox events
  outbox requeue EVENT_ID     return one dead event to delivery
  outbox requeue --all        return every dead event to delivery
  storage check               write, read and delete a probe; check the bucket is not public
  storage orphans             list stored objects no document or unfinished job refers to
  storage orphans --delete    ...and delete them (add --force past the safety limit)
  documents reprocess         read again every ready PDF whose page text drafting needs
                              (processed before drafting existed); --dry-run only lists

Requeueing is safe: consumers record each event they applied and skip a repeat.
"""

import argparse
import sys
import uuid
from collections.abc import Sequence
from typing import TextIO

from sqlalchemy.orm import Session, sessionmaker

from app.container import build_storage, checkable
from app.core.config import get_settings
from app.core.errors import StorageUnavailable
from app.db.session import create_db_engine, create_session_factory
from app.repositories.drafts import DocumentPageRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.outbox import OutboxRepository
from app.services.storage_cleanup import StorageReconciler
from app.storage.ports import FileStorage


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    groups = parser.add_subparsers(dest="group", required=True)
    outbox = groups.add_parser("outbox", help="the event outbox").add_subparsers(
        dest="command", required=True
    )
    outbox.add_parser("dead", help="list dead-lettered events")
    requeue = outbox.add_parser("requeue", help="return dead events to delivery")
    which = requeue.add_mutually_exclusive_group(required=True)
    which.add_argument("event_id", nargs="?", type=uuid.UUID)
    which.add_argument("--all", action="store_true")
    storage = groups.add_parser("storage", help="the file store").add_subparsers(
        dest="command", required=True
    )
    storage.add_parser("check", help="check access and that the bucket is private")
    orphans = storage.add_parser("orphans", help="find objects nothing refers to")
    orphans.add_argument("--delete", action="store_true")
    orphans.add_argument("--force", action="store_true", help="ignore the safety limit")
    orphans.add_argument("--grace-hours", type=float, default=None)
    documents = groups.add_parser("documents", help="uploaded documents").add_subparsers(
        dest="command", required=True
    )
    reprocess = documents.add_parser(
        "reprocess", help="queue documents without page text to be read again"
    )
    reprocess.add_argument("--dry-run", action="store_true")
    return parser


def run(
    argv: Sequence[str],
    session: Session,
    out: TextIO = sys.stdout,
    *,
    storage: FileStorage | None = None,
    grace_hours: float = 6.0,
) -> int:
    args = _parser().parse_args(argv)
    if args.group == "storage":
        if storage is None:
            raise ValueError("storage commands need the file store")
        return _storage(args, session, storage, out, grace_hours)
    if args.group == "documents":
        missing = DocumentPageRepository(session).documents_without_pages()
        for document_id in missing:
            out.write(f"{document_id}\n")
            if not args.dry_run:
                PostgresJobQueue(session).enqueue(document_id=str(document_id), kind="ingest")
        session.commit()
        verb = "would queue" if args.dry_run else "queued"
        out.write(f"{verb} {len(missing)} document(s); the worker reads them again\n")
        return 0
    outbox = OutboxRepository(session)
    if args.command == "dead":
        rows = outbox.dead()
        for row in rows:
            out.write(
                f"{row.event_id}  {row.kind}  {row.aggregate_type}:{row.aggregate_id}  "
                f"attempts={row.attempts}  dead_at={row.dead_at:%Y-%m-%d %H:%M}  "
                f"{(row.last_error or '')[:120]}\n"
            )
        out.write(f"{len(rows)} dead event(s)\n")
        return 0
    count = outbox.requeue(None if args.all else args.event_id)
    session.commit()
    out.write(f"requeued {count} event(s)\n")
    return 0 if count or args.all else 1


def _storage(
    args: argparse.Namespace,
    session: Session,
    storage: FileStorage,
    out: TextIO,
    grace_hours: float,
) -> int:
    if args.command == "check":
        store = checkable(storage)
        if store is None:
            out.write("local storage: nothing to check\n")
            return 0
        try:
            result = store.check()
        except StorageUnavailable as exc:
            out.write(f"FAILED: {exc.operation}: {exc.reason}\n")
            return 1
        public = {True: "PUBLIC (make the bucket private)", False: "private", None: "unknown"}
        out.write(f"read/write: {'ok' if result.read_write else 'FAILED'}\n")
        out.write(f"anonymous read: {public[result.publicly_readable]}\n")
        if result.soft_delete_days is not None:
            days = result.soft_delete_days
            note = "deletes are final" if days == 0 else "deleted files stay recoverable and billed"
            out.write(f"soft delete: {days:g} days ({note})\n")
        return 0 if result.ok else 1

    reconciler = StorageReconciler(
        session_factory=sessionmaker(bind=session.get_bind(), expire_on_commit=False),
        storage=storage,
        grace_hours=args.grace_hours if args.grace_hours is not None else grace_hours,
    )
    report = reconciler.run(delete=args.delete, force=args.force)
    for key in report.orphans:
        out.write(f"{key}\n")
    out.write(
        f"scanned {report.scanned}, orphans {len(report.orphans)}, within grace {report.recent}, "
        f"not ours {report.unknown}, deleted {report.deleted}\n"
    )
    if report.refused:
        out.write(
            "REFUSED: more than half of the documents' files would go; check DATABASE_URL "
            "and S3_BUCKET/S3_PREFIX, then use --force if it is really so\n"
        )
        return 1
    return 0


def main() -> int:
    settings = get_settings()
    factory = create_session_factory(create_db_engine(settings.database_url, pool_size=1))
    with factory() as session:
        return run(
            sys.argv[1:],
            session,
            storage=build_storage(settings),
            grace_hours=settings.storage_orphan_grace_hours,
        )


if __name__ == "__main__":
    raise SystemExit(main())
