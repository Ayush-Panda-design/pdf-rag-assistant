"""Admin-only routes. Read-only: they show who has signed in and change nothing."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import get_services, get_session, require_admin
from app.schemas.admin import AdminUsersView, AdminUserView
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("/users")
def list_users(
    response: Response,
    services: Annotated[ServiceFactory, Depends(get_services)],
    session: Annotated[Session, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> AdminUsersView:
    """People who have an account, most recent sign-in first."""
    response.headers["Cache-Control"] = "no-store"
    found = services.admin_service(session).users(limit)
    return AdminUsersView(
        total=found.total,
        signed_in_ever=found.signed_in_ever,
        users=[AdminUserView(**vars(row)) for row in found.users],
    )
