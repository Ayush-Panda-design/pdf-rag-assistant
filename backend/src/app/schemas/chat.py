import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ChatRequest(BaseModel):
    document_id: uuid.UUID
    message: Message
    conversation_id: uuid.UUID | None = None


class CitationView(BaseModel):
    source_id: str
    chunk_id: str
    page_start: int
    page_end: int
    section: str | None
    excerpt: str


class ChatResponse(BaseModel):
    # Letter kinds ("letter_needs_info", "letter_ready") join this list in the letters PR.
    kind: Literal["answer", "insufficient_context"]
    answer: str
    citations: list[CitationView]
    conversation_id: uuid.UUID
    message_id: uuid.UUID
