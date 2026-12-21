"""Admin-only routes. Read-only. Opening a user, chat or document is recorded in the audit log."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_services, get_session, get_settings_dep, require_admin
from app.core.config import Settings
from app.schemas.admin import (
    AdminAuditEntry,
    AdminConversationDetail,
    AdminDocumentText,
    AdminUserDetail,
    AdminUsersView,
)
from app.services.auth import AuthUser
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/admin", tags=["admin"])

Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]
Admin = Annotated[AuthUser, Depends(require_admin)]
Config = Annotated[Settings, Depends(get_settings_dep)]


@router.get("/users")
def list_users(
    _: Admin,
    response: Response,
    services: Services,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> AdminUsersView:
    """People who have an account, most recent sign-in first, with simple activity counts."""
    response.headers["Cache-Control"] = "no-store"
    return services.admin_service(session).users(limit)


@router.get("/users/{user_id}")
def user_detail(
    user_id: str,
    admin: Admin,
    request: Request,
    response: Response,
    services: Services,
    session: DbSession,
    settings: Config,
) -> AdminUserDetail:
    """One person's documents and chats (titles only). Logged."""
    response.headers["Cache-Control"] = "no-store"
    return services.admin_service(session).user_detail(
        admin_email=admin.email, ip=client_ip(request, settings), user_id=user_id
    )


@router.get("/users/{user_id}/documents/{document_id}")
def document_text(
    user_id: str,
    document_id: str,
    admin: Admin,
    request: Request,
    response: Response,
    services: Services,
    session: DbSession,
    settings: Config,
) -> AdminDocumentText:
    """The extracted text of one of their documents. Logged."""
    response.headers["Cache-Control"] = "no-store"
    return services.admin_service(session).document_text(
        admin_email=admin.email,
        ip=client_ip(request, settings),
        user_id=user_id,
        document_id=document_id,
    )


@router.get("/users/{user_id}/conversations/{conversation_id}")
def conversation(
    user_id: str,
    conversation_id: str,
    admin: Admin,
    request: Request,
    response: Response,
    services: Services,
    session: DbSession,
    settings: Config,
) -> AdminConversationDetail:
    """Every message in one of their chats. Logged."""
    response.headers["Cache-Control"] = "no-store"
    return services.admin_service(session).conversation(
        admin_email=admin.email,
        ip=client_ip(request, settings),
        user_id=user_id,
        conversation_id=conversation_id,
    )


@router.get("/audit")
def audit_log(
    _: Admin,
    response: Response,
    services: Services,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AdminAuditEntry]:
    """Who opened whose data, newest first."""
    response.headers["Cache-Control"] = "no-store"
    return services.admin_service(session).audit(limit)
