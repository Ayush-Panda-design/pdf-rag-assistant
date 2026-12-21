"""FastAPI dependencies. Every route that needs a person goes through get_current_owner."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AuthenticationRequired, Forbidden
from app.services.auth import AuthUser
from app.services.factory import ServiceFactory

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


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


def client_ip(request: Request, settings: Settings) -> str | None:
    """The caller's address. X-Forwarded-For is trusted only when a proxy is configured."""
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return request.client.host if request.client else None


def session_token(request: Request, settings: Settings) -> str | None:
    return request.cookies.get(settings.session_cookie_name) or None


def require_same_origin(request: Request) -> None:
    """Refuse state-changing requests that a different website made with the user's cookie."""
    if request.method in _SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None:
        return  # not a browser cross-site request (scripts, curl, tests)
    settings: Settings = request.app.state.settings
    own = f"{request.url.scheme}://{request.headers.get('host', '')}"
    if origin != own and origin not in settings.cors_origin_list:
        raise Forbidden("This request came from an unknown website.")


def current_user(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    services: Annotated[ServiceFactory, Depends(get_services)],
    session: Annotated[Session, Depends(get_session)],
) -> AuthUser:
    if settings.auth_mode == "demo":
        return AuthUser(
            id=settings.demo_owner_id,
            email="demo@localhost",
            name="Demo user",
            picture_url=None,
            has_password=False,
            has_google=False,
        )
    require_same_origin(request)
    token = session_token(request, settings)
    user = services.auth_service(session).authenticate(token) if token else None
    if user is None:
        raise AuthenticationRequired()
    return user


def is_admin_email(email: str, settings: Settings) -> bool:
    return email.strip().lower() in settings.admin_email_list


def require_admin(
    user: Annotated[AuthUser, Depends(current_user)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> AuthUser:
    """Only the emails listed in ADMIN_EMAILS get through. Everyone else sees a plain 403."""
    if not is_admin_email(user.email, settings):
        raise Forbidden("This page is for administrators.")
    return user


def get_current_owner(user: Annotated[AuthUser, Depends(current_user)]) -> str:
    """The id every query is scoped by. Tests replace this to act as another person."""
    return user.id
