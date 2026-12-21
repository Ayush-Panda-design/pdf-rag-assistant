"""What the admin dashboard shows. Read-only. Opening a user's data is written to the audit log.

Password hashes, session tokens and Google subject ids are never read here.
"""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.repositories.admin import AdminRepository
from app.repositories.users import UserRepository
from app.schemas.admin import (
    AdminAuditEntry,
    AdminChunkView,
    AdminConversationDetail,
    AdminConversationView,
    AdminDocumentText,
    AdminDocumentView,
    AdminMessageView,
    AdminUserDetail,
    AdminUsersView,
    AdminUserView,
)


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFoundError(f"{what} not found.") from None


def _document_view(d: Any) -> AdminDocumentView:
    return AdminDocumentView(
        id=str(d.id),
        filename=d.filename,
        status=d.status,
        page_count=d.page_count,
        created_at=d.created_at,
        error=d.error,
    )


class AdminService:
    def __init__(self, session: Session) -> None:
        self._users = UserRepository(session)
        self._admin = AdminRepository(session)

    def _user_view(self, *, rows: list) -> list[AdminUserView]:  # noqa: ANN401
        users = rows
        activity = self._admin.activity([str(u.id) for u in users])
        views = []
        for u in users:
            a = activity[str(u.id)]
            views.append(
                AdminUserView(
                    id=str(u.id),
                    email=u.email,
                    name=u.name,
                    signs_in_with=[
                        *(["password"] if u.password_hash else []),
                        *(["google"] if u.google_sub else []),
                    ],
                    created_at=u.created_at,
                    last_login_at=u.last_login_at,
                    documents=a.documents,
                    messages=a.messages,
                    letters=a.letters,
                    last_active_at=a.last_active_at,
                )
            )
        return views

    def users(self, limit: int) -> AdminUsersView:
        total, signed_in = self._users.counts()
        return AdminUsersView(
            total=total,
            signed_in_ever=signed_in,
            users=self._user_view(rows=self._users.newest_logins(limit)),
        )

    def _target(self, user_id: str):  # noqa: ANN202
        user = self._users.by_id(_uuid(user_id, "User"))
        if user is None:
            raise NotFoundError("User not found.")
        return user

    def user_detail(self, *, admin_email: str, ip: str | None, user_id: str) -> AdminUserDetail:
        user = self._target(user_id)
        self._admin.record(
            admin_email=admin_email,
            action="view_user",
            target_user_id=user_id,
            target_id=None,
            ip=ip,
        )
        return AdminUserDetail(
            user=self._user_view(rows=[user])[0],
            documents=[_document_view(d) for d in self._admin.documents_of(user_id)],
            conversations=[
                AdminConversationView(
                    id=str(c.id),
                    document_id=str(c.document_id),
                    document_filename=filename,
                    messages=count,
                    created_at=c.created_at,
                )
                for c, filename, count in self._admin.conversations_of(user_id)
            ],
        )

    def document_text(
        self, *, admin_email: str, ip: str | None, user_id: str, document_id: str
    ) -> AdminDocumentText:
        self._target(user_id)
        document = self._admin.document(user_id, _uuid(document_id, "Document"))
        if document is None:
            raise NotFoundError("Document not found.")
        self._admin.record(
            admin_email=admin_email,
            action="view_document",
            target_user_id=user_id,
            target_id=document_id,
            ip=ip,
        )
        return AdminDocumentText(
            document=_document_view(document),
            chunks=[
                AdminChunkView(
                    chunk_index=c.chunk_index,
                    page_start=c.page_start,
                    page_end=c.page_end,
                    section=c.section,
                    text=c.raw_text,
                )
                for c in self._admin.chunks_of(document.id)
            ],
        )

    def conversation(
        self, *, admin_email: str, ip: str | None, user_id: str, conversation_id: str
    ) -> AdminConversationDetail:
        self._target(user_id)
        found = self._admin.conversation(user_id, _uuid(conversation_id, "Conversation"))
        if found is None:
            raise NotFoundError("Conversation not found.")
        conversation, filename = found
        self._admin.record(
            admin_email=admin_email,
            action="view_conversation",
            target_user_id=user_id,
            target_id=conversation_id,
            ip=ip,
        )
        messages = self._admin.messages_of(conversation.id)
        return AdminConversationDetail(
            conversation=AdminConversationView(
                id=str(conversation.id),
                document_id=str(conversation.document_id),
                document_filename=filename,
                messages=len(messages),
                created_at=conversation.created_at,
            ),
            messages=[
                AdminMessageView(
                    id=str(m.id),
                    role=m.role,
                    kind=m.kind,
                    content=m.content,
                    citations=m.citations,
                    payload=m.payload,
                    created_at=m.created_at,
                )
                for m in messages
            ],
        )

    def audit(self, limit: int) -> list[AdminAuditEntry]:
        return [
            AdminAuditEntry(
                admin_email=a.admin_email,
                action=a.action,
                target_user_id=a.target_user_id,
                target_id=a.target_id,
                created_at=a.created_at,
            )
            for a in self._admin.audit_entries(limit)
        ]
