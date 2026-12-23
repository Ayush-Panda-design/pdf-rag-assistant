"""Request and response shapes for court-document drafts and the officer's profile."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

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


class PreviewBlock(BaseModel):
    """One block of the rendered document, drawn by the preview as the Word file lays it out."""

    type: Literal["paragraph", "table", "page_break"]
    align: Literal["left", "center", "right", "justify"] | None
    style: Literal["body", "quote", "heading", "caption"] | None
    number: int | None
    indent_first: bool
    runs: list[PreviewRun]
    rows: list[list[str]]


class DraftView(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    template: str
    title: str
    revision: int
    fields: list[FieldView]
    directions: list[DirectionView]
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
    created_at: datetime
    updated_at: datetime
    exported_at: datetime | None


class CreateDraftRequest(BaseModel):
    document_id: uuid.UUID
    template: str = "show_cause_wa_pending"


class UpdateDraftRequest(BaseModel):
    revision: int = Field(ge=1)
    # Field name -> new value (null or "" empties it). Every value given counts as the
    # officer's own, also when it equals what was extracted.
    fields: dict[str, str | None] = Field(default_factory=dict)
    # Fields (or "directions") whose current values the officer has checked and accepts.
    confirm: list[str] = Field(default_factory=list, max_length=100)
    # The quoted paragraphs of the order, replacing the current ones, when given.
    directions: list[str] | None = Field(default=None, max_length=12)
    # Also save the deponent's details for the next draft.
    save_profile: bool = False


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
