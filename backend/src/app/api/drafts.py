"""Court-document drafts made from an uploaded order, and the deponent's saved details."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_owner, get_services, get_session
from app.api.files import word_file
from app.schemas.drafts import (
    ChangeFormatRequest,
    CreateDraftRequest,
    DraftMessageReply,
    DraftMessageRequest,
    DraftSummary,
    DraftView,
    ProfileUpdate,
    ProfileView,
    RereadRequest,
    TemplateView,
    UpdateDraftRequest,
)
from app.services.factory import ServiceFactory

router = APIRouter(tags=["drafts"])

Owner = Annotated[str, Depends(get_current_owner)]
Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]


@router.get("/drafts/templates")
def list_templates(services: Services, session: DbSession) -> list[TemplateView]:
    return services.drafting_service(session).templates()


@router.post("/drafts", status_code=201)
def create_draft(
    body: CreateDraftRequest, owner_id: Owner, services: Services, session: DbSession
) -> DraftView:
    """Read the attached order and start a draft. One model call, counted like a message."""
    services.usage_service(session).charge_chat(owner_id)
    return services.drafting_service(session).create(
        owner_id=owner_id, document_id=body.document_id, template=body.template
    )


@router.get("/drafts")
def list_drafts(owner_id: Owner, services: Services, session: DbSession) -> list[DraftSummary]:
    """Every draft of this person, the one saved last first."""
    return services.drafting_service(session).list_saved(owner_id=owner_id)


@router.get("/documents/{document_id}/drafts")
def list_document_drafts(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> list[DraftSummary]:
    return services.drafting_service(session).list_saved(owner_id=owner_id, document_id=document_id)


@router.get("/drafts/{draft_id}")
def get_draft(
    draft_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> DraftView:
    return services.drafting_service(session).get(owner_id=owner_id, draft_id=draft_id)


@router.patch("/drafts/{draft_id}")
def update_draft(
    draft_id: uuid.UUID,
    body: UpdateDraftRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> DraftView:
    """Save the officer's corrections and confirmations. 409 if another window saved first."""
    return services.drafting_service(session).update(
        owner_id=owner_id,
        draft_id=draft_id,
        revision=body.revision,
        values=body.fields,
        confirm=body.confirm,
        directions=body.directions,
        save_profile=body.save_profile,
        undo_edits=body.undo_edits,
        paragraphs=body.paragraphs,
        rule_answers=body.rule_answers,
    )


@router.post("/drafts/{draft_id}/messages")
def message_draft(
    draft_id: uuid.UUID,
    body: DraftMessageRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> DraftMessageReply:
    """Change the open draft as the officer asks in their own words, or answer their question
    about a rule or the court order. Counted like a message. 409 if a change is asked for and the
    draft was changed elsewhere."""
    services.usage_service(session).charge_chat(owner_id)
    return services.chat_service(session).message_draft(
        owner_id=owner_id,
        draft_id=draft_id,
        revision=body.revision,
        message=body.message,
        earlier=body.earlier,
    )


@router.post("/drafts/{draft_id}/format")
def change_format(
    draft_id: uuid.UUID,
    body: ChangeFormatRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> DraftView:
    """Put the same facts into another format. No model call."""
    return services.drafting_service(session).change_format(
        owner_id=owner_id, draft_id=draft_id, revision=body.revision, template=body.template
    )


@router.post("/drafts/{draft_id}/reread")
def reread_draft(
    draft_id: uuid.UUID,
    body: RereadRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> DraftView:
    """Read the order again. What the officer entered or confirmed is kept."""
    services.usage_service(session).charge_chat(owner_id)
    return services.drafting_service(session).reread(
        owner_id=owner_id, draft_id=draft_id, revision=body.revision
    )


@router.get("/drafts/{draft_id}/document.docx", response_class=Response)
def export_draft(
    draft_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> Response:
    """The Word file. 409 DRAFT_HAS_ISSUES while anything blocks it."""
    name, content = services.drafting_service(session).export(owner_id=owner_id, draft_id=draft_id)
    return word_file(name, content)


@router.delete("/drafts/{draft_id}", status_code=204)
def delete_draft(
    draft_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> None:
    services.drafting_service(session).delete(owner_id=owner_id, draft_id=draft_id)


@router.get("/drafting/profile")
def get_profile(owner_id: Owner, services: Services, session: DbSession) -> ProfileView:
    return services.drafting_service(session).profile(owner_id)


@router.put("/drafting/profile")
def put_profile(
    body: ProfileUpdate, owner_id: Owner, services: Services, session: DbSession
) -> ProfileView:
    return services.drafting_service(session).save_profile(owner_id, body.fields)
