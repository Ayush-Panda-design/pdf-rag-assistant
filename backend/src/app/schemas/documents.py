import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class DocumentProgress(BaseModel):
    percent: int
    # The AI provider's daily limit is spent; processing continues by itself later.
    paused: bool


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    status: Literal["processing", "ready", "failed"]
    error: str | None
    page_count: int | None
    created_at: datetime
    # A book that comes with the app: everyone can ask about it and nobody can delete it.
    built_in: bool = False
    # Only while a document is processing, once there is something to report.
    progress: DocumentProgress | None = None


class UploadResponse(DocumentView):
    duplicate: bool = False
    # Documents queued before this one when it was accepted; 0 means it is next.
    queued_ahead: int | None = None


class PageView(BaseModel):
    """The text of one page, as it was read from the PDF or its scan."""

    page: int
    page_count: int | None
    text: str


class TopicsView(BaseModel):
    topics: list[str]
