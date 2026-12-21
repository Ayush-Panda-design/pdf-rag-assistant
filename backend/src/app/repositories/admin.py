"""Read-only views across every user's data, for the admin dashboard, plus the audit log."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AdminAudit, Chunk, Conversation, Document, Message


@dataclass(frozen=True)
class Activity:
    documents: int = 0
    messages: int = 0
    letters: int = 0
    last_active_at: datetime | None = None


class AdminRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def activity(self, owner_ids: list[str]) -> dict[str, Activity]:
        """Counts per user, in three grouped queries however many users there are."""
        docs = {
            owner: n
            for owner, n in self._session.execute(
                select(Document.owner_id, func.count())
                .where(Document.owner_id.in_(owner_ids))
                .group_by(Document.owner_id)
            )
        }
        sent = self._session.execute(
            select(
                Conversation.owner_id,
                func.count().filter(Message.role == "user"),
                func.count().filter(Message.kind == "letter_ready"),
                func.max(Message.created_at),
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.owner_id.in_(owner_ids))
            .group_by(Conversation.owner_id)
        )
        by_owner = {o: (m, ltr, last) for o, m, ltr, last in sent}
        return {
            owner: Activity(
                documents=docs.get(owner, 0),
                messages=by_owner.get(owner, (0, 0, None))[0],
                letters=by_owner.get(owner, (0, 0, None))[1],
                last_active_at=by_owner.get(owner, (0, 0, None))[2],
            )
            for owner in owner_ids
        }

    def documents_of(self, owner_id: str) -> list[Document]:
        return list(
            self._session.scalars(
                select(Document)
                .where(Document.owner_id == owner_id)
                .order_by(Document.created_at.desc())
            )
        )

    def document(self, owner_id: str, document_id: uuid.UUID) -> Document | None:
        return self._session.scalar(
            select(Document).where(Document.id == document_id, Document.owner_id == owner_id)
        )

    def chunks_of(self, document_id: uuid.UUID) -> list[Chunk]:
        return list(
            self._session.scalars(
                select(Chunk).where(Chunk.document_id == document_id).order_by(Chunk.chunk_index)
            )
        )

    def conversations_of(self, owner_id: str) -> list[tuple[Conversation, str, int]]:
        """(conversation, its document's filename, number of messages), newest first."""
        rows = self._session.execute(
            select(Conversation, Document.filename, func.count(Message.id))
            .join(Document, Document.id == Conversation.document_id)
            .outerjoin(Message, Message.conversation_id == Conversation.id)
            .where(Conversation.owner_id == owner_id)
            .group_by(Conversation.id, Document.filename)
            .order_by(Conversation.created_at.desc())
        )
        return list(rows)

    def conversation(
        self, owner_id: str, conversation_id: uuid.UUID
    ) -> tuple[Conversation, str] | None:
        row = self._session.execute(
            select(Conversation, Document.filename)
            .join(Document, Document.id == Conversation.document_id)
            .where(Conversation.id == conversation_id, Conversation.owner_id == owner_id)
        ).first()
        return None if row is None else (row[0], row[1])

    def messages_of(self, conversation_id: uuid.UUID) -> list[Message]:
        return list(
            self._session.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(
                    Message.created_at, Message.role.desc()
                )  # a turn shares one commit time: question first
            )
        )

    def record(
        self,
        *,
        admin_email: str,
        action: str,
        target_user_id: str,
        target_id: str | None,
        ip: str | None,
    ) -> None:
        self._session.add(
            AdminAudit(
                admin_email=admin_email,
                action=action,
                target_user_id=target_user_id,
                target_id=target_id,
                ip=ip,
            )
        )
        self._session.commit()

    def audit_entries(self, limit: int) -> list[AdminAudit]:
        return list(
            self._session.scalars(
                select(AdminAudit)
                .order_by(AdminAudit.created_at.desc(), AdminAudit.id.desc())
                .limit(limit)
            )
        )
