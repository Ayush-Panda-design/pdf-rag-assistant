from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AdminUserView(BaseModel):
    id: str
    email: str
    name: str
    signs_in_with: list[str]
    created_at: datetime
    last_login_at: datetime | None
    documents: int = 0
    messages: int = 0
    letters: int = 0
    last_active_at: datetime | None = None


class AdminUsersView(BaseModel):
    total: int
    signed_in_ever: int
    users: list[AdminUserView]


class AdminDocumentView(BaseModel):
    id: str
    filename: str
    status: str
    page_count: int | None
    created_at: datetime
    error: str | None = None


class AdminConversationView(BaseModel):
    id: str
    document_id: str
    document_filename: str
    messages: int
    created_at: datetime


class AdminUserDetail(BaseModel):
    user: AdminUserView
    documents: list[AdminDocumentView]
    conversations: list[AdminConversationView]


class AdminChunkView(BaseModel):
    chunk_index: int
    page_start: int
    page_end: int
    section: str | None
    text: str


class AdminDocumentText(BaseModel):
    document: AdminDocumentView
    chunks: list[AdminChunkView]


class AdminCitationView(BaseModel):
    """The part of a saved citation the admin screen shows. Saved citations may carry more."""

    model_config = ConfigDict(extra="allow")

    page_start: int
    page_end: int


class AdminMessageView(BaseModel):
    id: str
    role: str
    kind: str | None
    content: str
    citations: list[AdminCitationView] | None
    payload: dict[str, Any] | None
    created_at: datetime


class AdminConversationDetail(BaseModel):
    conversation: AdminConversationView
    messages: list[AdminMessageView]


class AdminAuditEntry(BaseModel):
    admin_email: str
    action: str
    target_user_id: str
    target_id: str | None
    created_at: datetime
