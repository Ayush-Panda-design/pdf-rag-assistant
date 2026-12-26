"""Request and response shapes for court-document drafts and the officer's profile."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.schemas.chat import CitationView, ClaimView
from app.schemas.text import Message, PlainText

FieldStatus = Literal["found", "check", "entered", "profile", "default"]


class TemplateView(BaseModel):
    id: str
    title: str
    when: str = Field(description="When an officer should choose this format.")


class FieldView(BaseModel):
    name: str
    label: str
    group: str
    kind: Literal["number", "year", "date", "text", "longtext", "choice"]
    required: bool
    options: list[str]
    help: str
    profile: bool
    value: str | None
    status: FieldStatus | None
    page: int | None
    quote: str | None
    # Asked for only while another field has one of these values.
    only_if_field: str | None
    only_if_values: list[str]


class DirectionView(BaseModel):
    text: str
    page: int | None
    status: FieldStatus


class EditView(BaseModel):
    """A paragraph of the format the officer removed, reworded or added."""

    key: str
    action: Literal["remove", "replace", "add"]
    heading: str
    text: str
    was: str
    confirmed: bool


class RuleView(BaseModel):
    """A rule of the built-in rule book on the claim. The officer decides whether it applies."""

    book: str
    law: str
    provision: str
    states: str
    page: int
    excerpt: str
    # "doubt": it may not fit the case; it is used only once the officer has answered `question`.
    origin: Literal["claim", "usual", "edit", "doubt"]
    question: str = ""
    key: str  # names it in `rule_answers`


class IssueView(BaseModel):
    code: str
    severity: Literal["blocking", "warning", "info"]
    message: str
    fields: list[str]


class PreviewRun(BaseModel):
    text: str
    bold: bool
    underline: bool
    italic: bool


class EditableView(BaseModel):
    """A paragraph the officer may change on the page."""

    key: str
    text: str  # its own wording, without the number the document gives it


class PreviewBlock(BaseModel):
    """One block of the rendered document, drawn by the preview as the Word file lays it out."""

    type: Literal["paragraph", "table", "page_break"]
    align: Literal["left", "center", "right", "justify"] | None
    style: Literal["body", "quote", "heading", "caption"] | None
    number: int | None
    indent_first: bool
    runs: list[PreviewRun]
    rows: list[list[str]]
    edit: EditableView | None = None


class DraftView(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    template: str
    title: str
    revision: int
    fields: list[FieldView]
    directions: list[DirectionView]
    edits: list[EditView]
    rules: list[RuleView]
    issues: list[IssueView]
    can_export: bool
    preview: list[PreviewBlock]
    pages_read: int | None
    pages_total: int | None
    created_at: datetime
    updated_at: datetime
    exported_at: datetime | None


class DraftSummary(BaseModel):
    id: uuid.UUID
    template: str
    title: str
    order: str | None = Field(description="The court order's file name; null without an order.")
    to_do: int = Field(description="How many points still block the download.")
    created_at: datetime
    updated_at: datetime
    exported_at: datetime | None


class CreateDraftRequest(BaseModel):
    document_id: uuid.UUID
    template: str = "show_cause_wa_pending"


class ParagraphChange(BaseModel):
    """A paragraph the officer reworded, removed or added on the page."""

    action: Literal["replace", "remove", "add"]
    key: str = Field(max_length=100)  # the paragraph; for add, the one the new paragraph follows
    text: PlainText = Field(default="", max_length=3000)


class UpdateDraftRequest(BaseModel):
    revision: int = Field(ge=1)
    # Field name -> new value (null or "" empties it). Every value given counts as the
    # officer's own, also when it equals what was extracted.
    fields: dict[str, str | None] = Field(default_factory=dict)
    # Fields (or "directions" or "edits") whose current values the officer has checked and accepts.
    confirm: list[str] = Field(default_factory=list, max_length=100)
    # The quoted paragraphs of the order, replacing the current ones, when given.
    directions: list[str] | None = Field(default=None, max_length=12)
    # Paragraphs changed on the page, in the officer's own words.
    paragraphs: list[ParagraphChange] = Field(default_factory=list, max_length=20)
    # Keys of changed paragraphs to put back as the format has them.
    undo_edits: list[str] = Field(default_factory=list, max_length=100)
    # For the key of a rule in doubt: whether it applies to this case and is to be used.
    rule_answers: dict[str, bool] = Field(default_factory=dict, max_length=20)
    # Also save the deponent's details for the next draft.
    save_profile: bool = False


class Exchange(BaseModel):
    """A message typed beside the open draft and the reply to it."""

    asked: Message
    answer: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class DraftMessageRequest(BaseModel):
    """What the officer asks or asks for beside the open draft."""

    revision: int = Field(ge=1)
    message: Message
    # What was said there just before, oldest first, so that "and for a lecturer?" is understood.
    # These messages are not saved, so the page sends them along.
    earlier: list[Exchange] = Field(default_factory=list, max_length=3)


class DraftMessageReply(BaseModel):
    """What was changed, or the answer to a question with the passages it came from."""

    answer: str
    draft: DraftView
    claims: list[ClaimView] = []
    citations: list[CitationView] = []
    dropped_claims: int = 0
    interpreted_as: str | None = None


class ChangeFormatRequest(BaseModel):
    revision: int = Field(ge=1)
    template: str


class RereadRequest(BaseModel):
    revision: int = Field(ge=1)


class ProfileView(BaseModel):
    fields: dict[str, str | None]
    age_recorded_on: str | None


class ProfileUpdate(BaseModel):
    fields: dict[str, str | None]
