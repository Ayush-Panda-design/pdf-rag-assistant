"""Repeated POSTs with the same Idempotency-Key return the first result instead of running again.

The client sends a fresh key per user action and the same key when it resends that action (after
a dropped connection, for example). Then:

1. The key is inserted as `in_progress` in its own short transaction; the unique key decides
   who is first.
2. A repeat with the same body gets the stored response if the first request is done, or 409
   (with Retry-After) while it is still running. A repeat with a different body gets 422.
3. If the first request fails, the key is released so a retry runs afresh. If its process dies,
   the key stays locked until its lease runs out, after which a retry may take over. Model calls
   cannot be undone, so a takeover can, rarely, cost a second model call.
"""

import hashlib
import json
import math
from collections.abc import Callable

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.errors import IdempotencyKeyReused, RequestInProgress
from app.repositories.idempotency import IdempotencyRepository


def request_hash(request: BaseModel) -> str:
    canonical = json.dumps(request.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class IdempotencyService:
    def __init__(self, session: Session, *, lease_seconds: int, ttl_hours: int) -> None:
        self._session = session
        self._keys = IdempotencyRepository(session)
        self._lease = lease_seconds
        self._ttl = ttl_hours
        self.replayed = False

    def run[T: BaseModel](
        self,
        *,
        user_id: str,
        route: str,
        key: str,
        request: BaseModel,
        response_model: type[T],
        call: Callable[[], T],
        status_code: int = 200,
    ) -> T:
        stored = self._begin(user_id=user_id, route=route, key=key, digest=request_hash(request))
        if stored is not None:
            self.replayed = True
            return response_model.model_validate(stored)
        try:
            result = call()
        except BaseException:
            self._session.rollback()
            self._keys.release(user_id=user_id, route=route, key=key)
            self._session.commit()
            raise
        self._keys.complete(
            user_id=user_id,
            route=route,
            key=key,
            status_code=status_code,
            response=result.model_dump(mode="json"),
        )
        self._session.commit()
        return result

    def _begin(
        self, *, user_id: str, route: str, key: str, digest: str
    ) -> dict[str, object] | None:
        """Claim the key (returns None: go ahead) or return the first request's response."""
        claimed = self._keys.claim_new(
            user_id=user_id,
            route=route,
            key=key,
            request_hash=digest,
            lease_seconds=self._lease,
            ttl_hours=self._ttl,
        )
        self._session.commit()
        if claimed:
            return None

        row = self._keys.get(user_id=user_id, route=route, key=key)
        if row is None:  # it expired and was purged between the two statements: start again
            return self._begin(user_id=user_id, route=route, key=key, digest=digest)
        if row.request_hash != digest:
            raise IdempotencyKeyReused()
        if row.state == "done" and row.response is not None:
            response = dict(row.response)
            self._session.commit()
            return response

        if self._keys.take_over(user_id=user_id, route=route, key=key, lease_seconds=self._lease):
            self._session.commit()
            return None
        wait = self._keys.seconds_left(user_id=user_id, route=route, key=key)
        self._session.commit()
        raise RequestInProgress(retry_after_seconds=min(10, max(1, math.ceil(wait))))
