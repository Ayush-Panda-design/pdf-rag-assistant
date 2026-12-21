"""Accounts and sign-in sessions."""

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import EmailTaken
from app.db.models import AuthSession, User

__all__ = ["AuthSession", "AuthSessionRepository", "User", "UserRepository"]


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def by_email(self, email: str) -> User | None:
        return self._session.scalar(select(User).where(User.email == email))

    def newest_logins(self, limit: int) -> list[User]:
        """Most recent sign-in first; accounts that never signed in come last."""
        return list(
            self._session.scalars(
                select(User)
                .order_by(User.last_login_at.desc().nulls_last(), User.created_at.desc())
                .limit(limit)
            )
        )

    def counts(self) -> tuple[int, int]:
        """(all accounts, accounts that have signed in at least once)."""
        total = self._session.scalar(select(func.count()).select_from(User)) or 0
        signed_in = self._session.scalar(
            select(func.count()).select_from(User).where(User.last_login_at.is_not(None))
        )
        return total, signed_in or 0

    def by_google_sub(self, sub: str) -> User | None:
        return self._session.scalar(select(User).where(User.google_sub == sub))

    def by_id(self, user_id: uuid.UUID) -> User | None:
        return self._session.get(User, user_id)

    def add(
        self,
        *,
        email: str,
        name: str,
        password_hash: str | None = None,
        google_sub: str | None = None,
        picture_url: str | None = None,
    ) -> User:
        user = User(
            email=email,
            name=name,
            password_hash=password_hash,
            google_sub=google_sub,
            picture_url=picture_url,
        )
        self._session.add(user)
        try:
            self._session.flush()
        except IntegrityError as exc:  # two sign-ups with the same email at the same moment
            self._session.rollback()
            raise EmailTaken() from exc
        return user


class AuthSessionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
    ) -> AuthSession:
        row = AuthSession(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            user_agent=(user_agent or "")[:300] or None,
            ip=ip,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def find_active(self, token_hash: str, now: datetime) -> tuple[AuthSession, User] | None:
        """The session and its user, or None when the token is unknown or has expired."""
        row = self._session.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.token_hash == token_hash, AuthSession.expires_at > now)
        ).first()
        return None if row is None else (row[0], row[1])

    def delete_by_token(self, token_hash: str) -> None:
        self._session.execute(delete(AuthSession).where(AuthSession.token_hash == token_hash))

    def delete_all_for_user(self, user_id: uuid.UUID) -> int:
        result = self._session.execute(delete(AuthSession).where(AuthSession.user_id == user_id))
        return int(getattr(result, "rowcount", 0) or 0)

    def delete_expired(self, user_id: uuid.UUID, now: datetime) -> None:
        self._session.execute(
            delete(AuthSession).where(AuthSession.user_id == user_id, AuthSession.expires_at <= now)
        )
