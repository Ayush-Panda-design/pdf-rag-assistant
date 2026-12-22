import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    status: Literal["processing", "ready", "failed"]
    error: str | None
    page_count: int | None
    created_at: datetime


class UploadResponse(DocumentView):
    duplicate: bool = False


class TopicsView(BaseModel):
    topics: list[str]
