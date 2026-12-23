"""Application factory. Run with: uvicorn app.main:create_app --factory"""

import threading
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.errors import register_error_handlers
from app.api.middleware import RequestContextMiddleware
from app.api.router import api_router
from app.container import Container, check_storage_on_start
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_db_engine, create_session_factory
from app.llm.base import LLMClient
from app.rag.library import LibraryBook
from app.rag.ports import Embedder
from app.services.auth import GoogleVerifier


def create_app(
    settings: Settings | None = None,
    *,
    embedder: Embedder | None = None,
    llm: LLMClient | None = None,
    google: GoogleVerifier | None = None,
    books: Sequence[LibraryBook] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    engine = create_db_engine(settings.database_url, pool_size=settings.db_pool_size)
    session_factory = create_session_factory(engine)
    container = Container(
        settings, session_factory, embedder=embedder, llm=llm, google=google, books=books
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        check_storage_on_start(settings, container.storage)
        stop = threading.Event()
        # With WORKER_ENABLED=false the worker runs as its own service: python -m app.worker
        threads = container.worker.start(stop) if settings.worker_enabled else []
        threads.append(container.library.start(stop))
        yield
        stop.set()
        for thread in threads:
            thread.join(timeout=10)

    app = FastAPI(title="Evidrion API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.services = container
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,  # the sign-in cookie must travel with cross-origin requests
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Idempotent-Replayed", "Retry-After"],
    )
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(api_router)
    return app
