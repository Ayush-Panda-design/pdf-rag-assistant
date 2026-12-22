"""Management commands. Run with: python -m app.cli <command>

  outbox dead                 list dead-lettered outbox events
  outbox requeue EVENT_ID     return one dead event to delivery
  outbox requeue --all        return every dead event to delivery

Requeueing is safe: consumers record each event they applied and skip a repeat.
"""

import argparse
import sys
import uuid
from collections.abc import Sequence
from typing import TextIO

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.repositories.outbox import OutboxRepository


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
    return parser


def run(argv: Sequence[str], session: Session, out: TextIO = sys.stdout) -> int:
    args = _parser().parse_args(argv)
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


def main() -> int:
    factory = create_session_factory(create_db_engine(get_settings().database_url, pool_size=1))
    with factory() as session:
        return run(sys.argv[1:], session)


if __name__ == "__main__":
    raise SystemExit(main())
