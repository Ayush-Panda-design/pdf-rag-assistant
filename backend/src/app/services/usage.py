"""What each person may do, and how much of it they have used."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.errors import LimitReached
from app.repositories.documents import DocumentRepository
from app.schemas.auth import UsageItem, UsageView
from app.services.rate_limit import Limit, RateLimiter, Usage

_MINUTE = 60
_DAY = 24 * 60 * 60


@dataclass(frozen=True)
class UsageLimits:
    chat_per_minute: int
    chat_per_day: int
    uploads_per_day: int
    max_documents: int


def _item(usage: Usage) -> UsageItem:
    return UsageItem(used=usage.used, limit=usage.limit, resets_in_seconds=usage.resets_in_seconds)


class UsageService:
    def __init__(
        self, *, session: Session, limits: UsageLimits, limiter: RateLimiter | None = None
    ) -> None:
        self._limits = limits
        self._documents = DocumentRepository(session)
        self._limiter = limiter or RateLimiter(session)

    def _chat(self, owner_id: str) -> list[Limit]:
        return [
            Limit(
                f"user:{owner_id}",
                "chat_minute",
                self._limits.chat_per_minute,
                _MINUTE,
                "messages per minute",
            ),
            Limit(
                f"user:{owner_id}",
                "chat_day",
                self._limits.chat_per_day,
                _DAY,
                "messages per day",
            ),
        ]

    def _upload(self, owner_id: str) -> Limit:
        return Limit(
            f"user:{owner_id}",
            "upload_day",
            self._limits.uploads_per_day,
            _DAY,
            "uploads per day",
        )

    def charge_chat(self, owner_id: str) -> None:
        """Count one message, or raise RateLimited before any AI call is made."""
        self._limiter.consume(self._chat(owner_id))

    def check_upload(self, owner_id: str) -> None:
        if self._documents.count_for_owner(owner_id=owner_id) >= self._limits.max_documents:
            raise LimitReached(
                f"You can keep up to {self._limits.max_documents} documents. "
                "Delete one to add another."
            )
        self._limiter.check([self._upload(owner_id)])

    def record_upload(self, owner_id: str) -> None:
        self._limiter.record([self._upload(owner_id)])

    def snapshot(self, owner_id: str) -> UsageView:
        minute, day = self._chat(owner_id)
        upload = self._limiter.usage(self._upload(owner_id))
        return UsageView(
            chat_per_minute=_item(self._limiter.usage(minute)),
            chat_per_day=_item(self._limiter.usage(day)),
            uploads_per_day=_item(upload),
            documents=UsageItem(
                used=self._documents.count_for_owner(owner_id=owner_id),
                limit=self._limits.max_documents,
                resets_in_seconds=0,
            ),
        )
