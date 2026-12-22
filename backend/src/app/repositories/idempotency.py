"""Idempotency keys. Flushes but never commits: the caller owns the transaction."""

from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import IdempotencyKey


def _seconds(value: float) -> Any:
    return func.make_interval(0, 0, 0, 0, 0, 0, value)


class IdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _pk(self, user_id: str, route: str, key: str) -> list[Any]:
        return [
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.route == route,
            IdempotencyKey.key == key,
        ]

    def claim_new(
        self,
        *,
        user_id: str,
        route: str,
        key: str,
        request_hash: str,
        lease_seconds: float,
        ttl_hours: int,
    ) -> bool:
        """Insert the key as in progress. The unique key, not a prior read, decides who is first:
        returns False if the key already exists (an expired one is cleared first)."""
        self._session.execute(
            delete(IdempotencyKey).where(
                *self._pk(user_id, route, key), IdempotencyKey.expires_at < func.now()
            )
        )
        inserted = self._session.execute(
            insert(IdempotencyKey)
            .values(
                user_id=user_id,
                route=route,
                key=key,
                request_hash=request_hash,
                state="in_progress",
                locked_until=func.now() + _seconds(lease_seconds),
                expires_at=func.now() + func.make_interval(0, 0, 0, 0, ttl_hours),
            )
            .on_conflict_do_nothing()
            .returning(IdempotencyKey.key)
        ).first()
        return inserted is not None

    def get(self, *, user_id: str, route: str, key: str) -> IdempotencyKey | None:
        return self._session.scalars(
            select(IdempotencyKey).where(*self._pk(user_id, route, key))
        ).first()

    def take_over(self, *, user_id: str, route: str, key: str, lease_seconds: float) -> bool:
        """Take an in-progress key whose lease ran out (its request most likely died)."""
        result = self._session.execute(
            update(IdempotencyKey)
            .where(
                *self._pk(user_id, route, key),
                IdempotencyKey.state == "in_progress",
                IdempotencyKey.locked_until < func.now(),
            )
            .values(locked_until=func.now() + _seconds(lease_seconds))
        )
        return bool(getattr(result, "rowcount", 0))

    def seconds_left(self, *, user_id: str, route: str, key: str) -> float:
        left = self._session.scalar(
            select(func.extract("epoch", IdempotencyKey.locked_until - func.now())).where(
                *self._pk(user_id, route, key)
            )
        )
        return max(0.0, float(left or 0))

    def complete(
        self, *, user_id: str, route: str, key: str, status_code: int, response: dict[str, Any]
    ) -> None:
        self._session.execute(
            update(IdempotencyKey)
            .where(*self._pk(user_id, route, key))
            .values(state="done", status_code=status_code, response=response)
        )

    def release(self, *, user_id: str, route: str, key: str) -> None:
        """Forget an in-progress key whose request failed, so a retry runs it afresh."""
        self._session.execute(
            delete(IdempotencyKey).where(
                *self._pk(user_id, route, key), IdempotencyKey.state == "in_progress"
            )
        )

    def purge_expired(self) -> int:
        result = self._session.execute(
            delete(IdempotencyKey).where(IdempotencyKey.expires_at < func.now())
        )
        return int(getattr(result, "rowcount", 0) or 0)
