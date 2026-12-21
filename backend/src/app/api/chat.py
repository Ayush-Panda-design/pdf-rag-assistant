import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_owner, get_services, get_session
from app.schemas.chat import ChatHistory, ChatRequest, ChatResponse
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/chat", tags=["chat"])

Owner = Annotated[str, Depends(get_current_owner)]
Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]


@router.get("/history")
def history(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> ChatHistory:
    """The latest saved chat about a document, so it comes back after logging out and in."""
    return services.chat_service(session).history(owner_id=owner_id, document_id=document_id)


@router.post("")
def chat(
    body: ChatRequest, owner_id: Owner, services: Services, session: DbSession
) -> ChatResponse:
    """Answer a question, or draft a letter, strictly from the given document."""
    services.usage_service(session).charge_chat(owner_id)
    return services.chat_service(session).handle(
        owner_id=owner_id,
        document_id=body.document_id,
        message=body.message,
        conversation_id=body.conversation_id,
        timezone=body.timezone,
    )
