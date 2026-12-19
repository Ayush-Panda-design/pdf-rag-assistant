"""FastAPI dependencies. get_current_owner is the seam where real authentication plugs in."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.services.factory import ServiceFactory


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()


def get_services(request: Request) -> ServiceFactory:
    services: ServiceFactory = request.app.state.services
    return services


def get_current_owner(request: Request) -> str:
    """Demo stub. Replace the body with JWT validation; every caller keeps working."""
    settings: Settings = request.app.state.settings
    return settings.demo_owner_id
