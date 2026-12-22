"""The worker as its own process: python -m app.worker

Run it beside the API (with WORKER_ENABLED=false there) so long documents are processed
without slowing requests, and so the API can restart without interrupting a job. Several
copies may run at once: jobs are claimed with SKIP LOCKED. On SIGTERM or Ctrl+C each thread
finishes the job it is on and stops; a job cut off by a hard kill is recovered by
another worker and resumes from its last finished step.
"""

import logging
import signal
import threading
from types import FrameType

from app.container import Container, check_storage_on_start
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory

logger = logging.getLogger("app.worker")


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_db_engine(settings.database_url, pool_size=settings.db_pool_size)
    container = Container(settings, create_session_factory(engine))
    check_storage_on_start(settings, container.storage)
    stop = threading.Event()

    def request_stop(signum: int, _frame: FrameType | None) -> None:
        logger.info("worker_stopping", extra={"ctx": {"signal": signum}})
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    container.worker.recover()
    threads = container.worker.start(stop)
    logger.info("worker_started", extra={"ctx": {"lanes": [t.name for t in threads]}})
    while any(t.is_alive() for t in threads):
        for thread in threads:
            thread.join(timeout=1)
    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
