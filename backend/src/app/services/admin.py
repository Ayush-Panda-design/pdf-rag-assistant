"""What the admin dashboard shows. Read-only, and never includes password or token data."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.repositories.users import UserRepository


@dataclass(frozen=True)
class AdminUserRow:
    id: str
    email: str
    name: str
    signs_in_with: list[str]
    created_at: datetime
    last_login_at: datetime | None


@dataclass(frozen=True)
class AdminUserList:
    total: int
    signed_in_ever: int
    users: list[AdminUserRow]


class AdminService:
    def __init__(self, session: Session) -> None:
        self._users = UserRepository(session)

    def users(self, limit: int) -> AdminUserList:
        total, signed_in = self._users.counts()
        rows = [
            AdminUserRow(
                id=str(u.id),
                email=u.email,
                name=u.name,
                signs_in_with=[
                    *(["password"] if u.password_hash else []),
                    *(["google"] if u.google_sub else []),
                ],
                created_at=u.created_at,
                last_login_at=u.last_login_at,
            )
            for u in self._users.newest_logins(limit)
        ]
        return AdminUserList(total=total, signed_in_ever=signed_in, users=rows)
