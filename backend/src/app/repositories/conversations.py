"""Conversation and message persistence. Every lookup is scoped by owner."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Conversation, Message

# The row type services see, so they need not import the database layer.
MessageRow = Message


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, *, owner_id: str, document_id: uuid.UUID) -> Conversation:
        conversation = Conversation(owner_id=owner_id, document_id=document_id)
        self._session.add(conversation)
        self._session.flush()
        return conversation

    def get(
        self, *, owner_id: str, conversation_id: uuid.UUID, document_id: uuid.UUID
    ) -> Conversation:
        """A conversation belongs to one document; any mismatch is reported as not found."""
        conversation = self._session.scalar(
            select(Conversation).where(
                Conversation.id == conversation_id,
                Conversation.owner_id == owner_id,
                Conversation.document_id == document_id,
            )
        )
        if conversation is None:
            raise NotFoundError("Conversation not found.")
        return conversation

    def latest_for_document(self, *, owner_id: str, document_id: uuid.UUID) -> Conversation | None:
        """The newest conversation this owner has about the document, if any."""
        return self._session.scalar(
            select(Conversation)
            .where(Conversation.owner_id == owner_id, Conversation.document_id == document_id)
            .order_by(Conversation.created_at.desc())
            .limit(1)
        )

    def list_for_document(
        self, *, owner_id: str, document_id: uuid.UUID, limit: int
    ) -> list[tuple[uuid.UUID, str, datetime]]:
        """(id, first message, time of the last message) of this owner's chats about the document,
        the one used last first."""
        spoken = (
            select(
                Message.conversation_id.label("id"),
                func.max(Message.created_at).label("last"),
                func.array_agg(aggregate_order_by(Message.content, Message.created_at.asc()))
                .filter(Message.role == "user")
                .label("asked"),
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(Conversation.owner_id == owner_id, Conversation.document_id == document_id)
            .group_by(Message.conversation_id)
            .subquery()
        )
        rows = self._session.execute(
            select(spoken.c.id, spoken.c.asked[1], spoken.c.last)
            .order_by(spoken.c.last.desc())
            .limit(limit)
        )
        return [(row[0], row[1] or "", row[2]) for row in rows]

    def reply(
        self, *, owner_id: str, message_id: uuid.UUID, kind: str, lock: bool = False
    ) -> Message:
        """One saved reply of the given kind. Someone else's is reported as not found. `lock` keeps
        it from being changed by anyone else until this transaction ends."""
        query = (
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == message_id,
                Message.role == "assistant",
                Message.kind == kind,
                Conversation.owner_id == owner_id,
            )
        )
        message = self._session.scalar(query.with_for_update(of=Message) if lock else query)
        if message is None:
            raise NotFoundError("Message not found.")
        return message

    def rewrite(
        self,
        message: Message,
        *,
        content: str,
        citations: list[dict[str, Any]],
        payload: dict[str, Any],
    ) -> None:
        message.content, message.citations, message.payload = content, citations, payload
        self._session.flush()

    def list_messages(self, *, conversation_id: uuid.UUID) -> list[Message]:
        """Oldest first. A turn's two rows share one commit time, and 'user' sorts after
        'assistant', so descending role puts the question before its reply."""
        return list(
            self._session.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at, Message.role.desc())
            )
        )

    def add_message(
        self,
        *,
        conversation_id: uuid.UUID,
        role: str,
        content: str,
        kind: str | None = None,
        citations: list[dict[str, Any]] | None = None,
        payload: dict[str, Any] | None = None,
        answerable: bool | None = None,
        model: str | None = None,
        prompt_version: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        latency_ms: int | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            role=role,
            content=content,
            kind=kind,
            citations=citations,
            payload=payload,
            answerable=answerable,
            model=model,
            prompt_version=prompt_version,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
        )
        self._session.add(message)
        self._session.flush()
        return message
