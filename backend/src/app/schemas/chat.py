import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, StringConstraints

from app.schemas.text import plain

Message = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]

LetterText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000),
    BeforeValidator(plain),
]

Kind = Literal[
    "answer",
    "insufficient_context",
    "letter_needs_info",
    "letter_ready",
    "letter_rejected",
    "clarification",
    "draft_ready",  # a court document was prepared; `draft` says which
    "chat",  # small talk, help with the app, or a message that is not about the PDF
]


class ChatRequest(BaseModel):
    document_id: uuid.UUID
    message: Message
    conversation_id: uuid.UUID | None = None
    # A court order the officer uploaded, attached in the chat of a built-in rule book: the case is
    # read from it and the rules from the book. It stays attached for the rest of the chat.
    order_id: uuid.UUID | None = None
    # The browser's IANA time zone, e.g. "Asia/Kolkata", so "today" is the user's today.
    timezone: str | None = Field(default=None, max_length=64)


class UpdateLetterRequest(BaseModel):
    revision: int = Field(ge=0)  # the `letter_revision` the officer started from
    text: LetterText


class CitationView(BaseModel):
    source_id: str
    chunk_id: str
    page_start: int
    page_end: int
    section: str | None
    excerpt: str
    book: str | None = None  # the built-in rule book, when it is not the open document
    document_id: uuid.UUID | None = None  # to open the whole page; empty in older saved replies


class ClaimView(BaseModel):
    """One sentence or list item of an answer, with the ids of the sources it cites.

    A citation shows which passage the sentence was taken from; it is not a check that the
    passage supports it.
    """

    kind: Literal["fact", "not_stated"]
    text: str
    source_ids: list[str]  # ids from `citations`; empty for not_stated


class LetterSegmentView(BaseModel):
    tag: Literal["DOC", "USER", "FORMAL"]
    text: str
    citations: list[CitationView]  # DOC segments only


class DraftLink(BaseModel):
    """The court document a reply prepared, to open and complete."""

    id: uuid.UUID
    template: str
    title: str
    document_id: uuid.UUID | None = None  # the order it was made from, or the rule book


class ChatResponse(BaseModel):
    kind: Kind
    answer: str  # the answer, the full letter text, the questions to ask, or the refusal text
    citations: list[CitationView]
    claims: list[ClaimView] = Field(default_factory=list)  # answer: the sentences and their sources
    dropped_claims: int = 0  # answer: sentences left out because they cited nothing supplied
    questions: list[str] = Field(default_factory=list)  # letter_needs_info
    letter: list[LetterSegmentView] | None = None  # letter_ready
    letter_revision: int = 0  # letter_ready: how often the officer has saved changes to it
    letter_original: str | None = None  # letter_ready: as first written, once it was changed
    # clarification, chat: the choices offered. draft_ready: the answers to `rule_question`.
    options: list[str] = Field(default_factory=list)
    # draft_ready: a rule of the manual that may not fit the case, with its page in `citations`.
    rule_question: str | None = None
    issues: list[str] = Field(default_factory=list)  # letter_ready: problems to read before sending
    interpreted_as: str | None = None  # how the question was understood, when it was rephrased
    draft: DraftLink | None = None  # draft_ready
    conversation_id: uuid.UUID
    message_id: uuid.UUID


class AttachedOrder(BaseModel):
    id: uuid.UUID
    filename: str


class ChatHistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    text: str  # what the person typed (user messages)
    order: AttachedOrder | None = None  # the court order sent with it (user messages)
    response: ChatResponse | None = None  # the reply; a letter as last saved (assistant)


class ChatListItem(BaseModel):
    """One saved chat about a document, named by its first message."""

    id: uuid.UUID
    title: str
    last_message_at: datetime


class ChatHistory(BaseModel):
    conversation_id: uuid.UUID | None  # None when there is no chat about this document yet
    items: list[ChatHistoryItem]
