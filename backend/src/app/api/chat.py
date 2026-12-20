from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_owner, get_services, get_session
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/chat", tags=["chat"])

Owner = Annotated[str, Depends(get_current_owner)]
Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]


@router.post("")
def chat(
    body: ChatRequest, owner_id: Owner, services: Services, session: DbSession
) -> ChatResponse:
    """Answer a question strictly from the given document, with citations, or say it can't."""
    return services.qa_service(session).answer(
        owner_id=owner_id,
        document_id=body.document_id,
        message=body.message,
        conversation_id=body.conversation_id,
    )
