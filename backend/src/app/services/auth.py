"""Accounts: sign up, sign in (password or Google), sessions, and sign out."""

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy.orm import Session

from app.core.errors import (
    EmailTaken,
    GoogleAuthFailed,
    InvalidCredentials,
    ValidationFailed,
    WeakPassword,
)
from app.core.security import (
    DUMMY_HASH,
    hash_password,
    new_session_token,
    password_problem,
    token_digest,
    verify_password,
)
from app.repositories.users import AuthSessionRepository, User, UserRepository
from app.services.rate_limit import Limit, RateLimiter

logger = logging.getLogger("app.auth")

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
_FAILURE_WINDOW = 15 * 60
_HOUR = 60 * 60
_TOUCH_AFTER = timedelta(minutes=5)


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool
    name: str
    picture: str | None


class GoogleVerifier(Protocol):
    def verify(self, credential: str) -> GoogleIdentity: ...


@dataclass(frozen=True)
class AuthPolicy:
    password_min_length: int
    session_ttl_days: int
    login_failures_per_email: int
    login_failures_per_ip: int
    signups_per_ip_per_hour: int


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: str
    name: str
    picture_url: str | None
    has_password: bool
    has_google: bool


@dataclass(frozen=True)
class SignedIn:
    user: AuthUser
    token: str
    max_age_seconds: int


def normalise_email(raw: str) -> str:
    email = raw.strip().lower()
    if len(email) > 254 or not _EMAIL.match(email):
        raise ValidationFailed("Enter a valid email address.")
    return email


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _view(user: User) -> AuthUser:
    return AuthUser(
        id=str(user.id),
        email=user.email,
        name=user.name,
        picture_url=user.picture_url,
        has_password=user.password_hash is not None,
        has_google=user.google_sub is not None,
    )


class AuthService:
    def __init__(
        self,
        *,
        session: Session,
        policy: AuthPolicy,
        google: GoogleVerifier | None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self._session = session
        self._policy = policy
        self._google = google
        self._users = UserRepository(session)
        self._sessions = AuthSessionRepository(session)
        self._limiter = limiter or RateLimiter(session)

    # --- sign up / sign in -----------------------------------------------------------------

    def signup(
        self, *, email: str, password: str, name: str, ip: str | None, user_agent: str | None
    ) -> SignedIn:
        address = normalise_email(email)
        self._limiter.consume(
            [
                Limit(
                    f"ip:{ip}",
                    "signup",
                    self._policy.signups_per_ip_per_hour,
                    _HOUR,
                    "sign-ups from your network",
                )
            ]
        )
        problem = password_problem(
            password, email=address, min_length=self._policy.password_min_length
        )
        if problem:
            raise WeakPassword(problem)
        if self._users.by_email(address) is not None:
            raise EmailTaken()
        user = self._users.add(
            email=address,
            name=_clean_name(name) or address.split("@")[0],
            password_hash=hash_password(password),
        )
        return self._start_session(user, ip, user_agent)

    def login(
        self, *, email: str, password: str, ip: str | None, user_agent: str | None
    ) -> SignedIn:
        address = email.strip().lower()
        limits = [
            Limit(
                f"email:{_digest(address)}",
                "login_failed_email",
                self._policy.login_failures_per_email,
                _FAILURE_WINDOW,
                "sign-in attempts for this account",
            ),
            Limit(
                f"ip:{ip}",
                "login_failed_ip",
                self._policy.login_failures_per_ip,
                _FAILURE_WINDOW,
                "sign-in attempts from your network",
            ),
        ]
        self._limiter.check(limits)
        user = self._users.by_email(address)
        stored = user.password_hash if user and user.password_hash else DUMMY_HASH
        matches = verify_password(password, stored)  # always run, so timing reveals nothing
        if user is None or user.password_hash is None or not matches:
            self._limiter.record(limits)
            raise InvalidCredentials()
        return self._start_session(user, ip, user_agent)

    def login_with_google(
        self, *, credential: str, ip: str | None, user_agent: str | None
    ) -> SignedIn:
        if self._google is None:
            raise GoogleAuthFailed("Sign-in with Google is not set up.")
        identity = self._google.verify(credential)
        if not identity.email_verified or not identity.email:
            raise GoogleAuthFailed("Your Google email address is not verified.")
        address = identity.email.strip().lower()

        user = self._users.by_google_sub(identity.sub)
        if user is None:
            existing = self._users.by_email(address)
            if existing is not None:  # same verified email: this is the same person
                existing.google_sub = identity.sub
                existing.picture_url = existing.picture_url or identity.picture
                user = existing
            else:
                user = self._users.add(
                    email=address,
                    name=_clean_name(identity.name) or address.split("@")[0],
                    google_sub=identity.sub,
                    picture_url=identity.picture,
                )
        return self._start_session(user, ip, user_agent)

    # --- sessions --------------------------------------------------------------------------

    def authenticate(self, token: str) -> AuthUser | None:
        now = datetime.now(UTC)
        found = self._sessions.find_active(token_digest(token), now)
        if found is None:
            return None
        auth_session, user = found
        if now - auth_session.last_seen_at > _TOUCH_AFTER:
            auth_session.last_seen_at = now
            self._session.commit()
        return _view(user)

    def logout(self, token: str) -> None:
        self._sessions.delete_by_token(token_digest(token))
        self._session.commit()

    def logout_everywhere(self, user_id: str) -> int:
        count = self._sessions.delete_all_for_user(uuid.UUID(user_id))
        self._session.commit()
        return count

    def _start_session(self, user: User, ip: str | None, user_agent: str | None) -> SignedIn:
        now = datetime.now(UTC)
        ttl = timedelta(days=self._policy.session_ttl_days)
        token = new_session_token()
        user.last_login_at = now
        self._sessions.delete_expired(user.id, now)
        self._sessions.add(
            user_id=user.id,
            token_hash=token_digest(token),
            expires_at=now + ttl,
            user_agent=user_agent,
            ip=ip,
        )
        self._session.commit()
        logger.info("signed_in", extra={"ctx": {"user_id": str(user.id)}})
        return SignedIn(_view(user), token, int(ttl.total_seconds()))


def _clean_name(name: str) -> str:
    return " ".join(name.split())[:80]
