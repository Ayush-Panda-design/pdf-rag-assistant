from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import (
    client_ip,
    current_user,
    get_services,
    get_session,
    get_settings_dep,
    is_admin_email,
    require_same_origin,
    session_token,
)
from app.core.config import Settings
from app.schemas.auth import (
    AuthConfig,
    GoogleLoginRequest,
    LoginRequest,
    SignupRequest,
    UsageView,
    UserView,
)
from app.services.auth import AuthUser, SignedIn
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/auth", tags=["auth"])

Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings_dep)]
User = Annotated[AuthUser, Depends(current_user)]


def _view(user: AuthUser, settings: Settings) -> UserView:
    admin = is_admin_email(user.email, settings)
    return UserView(
        id=user.id,
        email=user.email,
        name=user.name,
        picture_url=user.picture_url,
        has_password=user.has_password,
        has_google=user.has_google,
        is_admin=admin,
        max_upload_mb=settings.admin_max_upload_mb if admin else settings.max_upload_mb,
        max_pdf_pages=settings.admin_max_pdf_pages if admin else settings.max_pdf_pages,
    )


def _start(response: Response, settings: Settings, signed_in: SignedIn) -> UserView:
    response.set_cookie(
        settings.session_cookie_name,
        signed_in.token,
        max_age=signed_in.max_age_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return _view(signed_in.user, settings)


def _forget(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite=settings.cookie_samesite,
    )


@router.get("/config")
def auth_config(settings: Config) -> AuthConfig:
    return AuthConfig(
        mode=settings.auth_mode,
        google_client_id=settings.google_client_id,
        password_min_length=settings.password_min_length,
    )


@router.post("/signup", dependencies=[Depends(require_same_origin)])
def signup(
    body: SignupRequest,
    request: Request,
    response: Response,
    settings: Config,
    services: Services,
    session: DbSession,
) -> UserView:
    signed_in = services.auth_service(session).signup(
        email=body.email,
        password=body.password,
        name=body.name,
        ip=client_ip(request, settings),
        user_agent=request.headers.get("user-agent"),
    )
    return _start(response, settings, signed_in)


@router.post("/login", dependencies=[Depends(require_same_origin)])
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: Config,
    services: Services,
    session: DbSession,
) -> UserView:
    signed_in = services.auth_service(session).login(
        email=body.email,
        password=body.password,
        ip=client_ip(request, settings),
        user_agent=request.headers.get("user-agent"),
    )
    return _start(response, settings, signed_in)


@router.post("/google", dependencies=[Depends(require_same_origin)])
def google_login(
    body: GoogleLoginRequest,
    request: Request,
    response: Response,
    settings: Config,
    services: Services,
    session: DbSession,
) -> UserView:
    signed_in = services.auth_service(session).login_with_google(
        credential=body.credential,
        ip=client_ip(request, settings),
        user_agent=request.headers.get("user-agent"),
    )
    return _start(response, settings, signed_in)


@router.post("/logout", status_code=204, dependencies=[Depends(require_same_origin)])
def logout(request: Request, settings: Config, services: Services, session: DbSession) -> Response:
    token = session_token(request, settings)
    if token:
        services.auth_service(session).logout(token)
    response = Response(status_code=204)
    _forget(response, settings)
    return response


@router.post("/logout-all", status_code=204, dependencies=[Depends(require_same_origin)])
def logout_everywhere(
    user: User, settings: Config, services: Services, session: DbSession
) -> Response:
    services.auth_service(session).logout_everywhere(user.id)
    response = Response(status_code=204)
    _forget(response, settings)
    return response


@router.get("/me")
def me(user: User, settings: Config) -> UserView:
    return _view(user, settings)


@router.get("/usage")
def usage(user: User, services: Services, session: DbSession) -> UsageView:
    return services.usage_service(session).snapshot(user.id)
