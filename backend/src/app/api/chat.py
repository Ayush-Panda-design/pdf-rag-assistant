import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy.orm import Session

from app.api.deps import get_current_owner, get_services, get_session
from app.api.files import word_file
from app.schemas.chat import (
    ChatHistory,
    ChatListItem,
    ChatRequest,
    ChatResponse,
    UpdateLetterRequest,
)
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/chat", tags=["chat"])

Owner = Annotated[str, Depends(get_current_owner)]
Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]
# A UUID per user action, resent unchanged when the same action is retried (see 4.10a).
IdempotencyKeyHeader = Annotated[str | None, Header(min_length=1, max_length=200)]


@router.get("/history")
def history(
    document_id: uuid.UUID,
    owner_id: Owner,
    services: Services,
    session: DbSession,
    conversation_id: uuid.UUID | None = None,
) -> ChatHistory:
    """A saved chat about a document, so it comes back after logging out and in: the given one,
    or the latest."""
    return services.chat_service(session).history(
        owner_id=owner_id, document_id=document_id, conversation_id=conversation_id
    )


@router.get("/conversations")
def conversations(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> list[ChatListItem]:
    """Every saved chat about a document, to open an earlier one again."""
    return services.chat_service(session).chats(owner_id=owner_id, document_id=document_id)


@router.patch("/messages/{message_id}/letter")
def edit_letter(
    message_id: uuid.UUID,
    body: UpdateLetterRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> ChatResponse:
    """Save the officer's own changes to a finished letter. 409 if another window saved first."""
    return services.chat_service(session).edit_letter(
        owner_id=owner_id, message_id=message_id, revision=body.revision, text=body.text
    )


@router.get("/messages/{message_id}/letter.docx", response_class=Response)
def export_letter(
    message_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> Response:
    """A finished letter as a Word file."""
    name, content = services.chat_service(session).export_letter(
        owner_id=owner_id, message_id=message_id
    )
    return word_file(name, content)


@router.post("")
def chat(
    body: ChatRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
    response: Response,
    idempotency_key: IdempotencyKeyHeader = None,
) -> ChatResponse:
    """Answer a question, or draft a letter, strictly from the given document.

    With an `Idempotency-Key` header, a repeat of the same request returns the first answer
    (marked `Idempotent-Replayed: true`) without a second model call or usage charge.
    """

    def answer() -> ChatResponse:
        services.usage_service(session).charge_chat(owner_id)
        return services.chat_service(session).handle(
            owner_id=owner_id,
            document_id=body.document_id,
            message=body.message,
            conversation_id=body.conversation_id,
            order_id=body.order_id,
            timezone=body.timezone,
        )

    if idempotency_key is None:
        return answer()
    idempotency = services.idempotency_service(session)
    result = idempotency.run(
        user_id=owner_id,
        route="POST /chat",
        key=idempotency_key,
        request=body,
        response_model=ChatResponse,
        call=answer,
    )
    if idempotency.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    return result
