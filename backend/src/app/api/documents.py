import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import (
    current_user,
    get_current_owner,
    get_services,
    get_session,
    get_settings_dep,
    is_admin_email,
)
from app.core.config import Settings
from app.schemas.documents import DocumentView, PageView, TopicsView, UploadResponse
from app.schemas.search import SearchRequest, SearchResponse
from app.services.auth import AuthUser
from app.services.factory import ServiceFactory

router = APIRouter(prefix="/documents", tags=["documents"])

Owner = Annotated[str, Depends(get_current_owner)]
Services = Annotated[ServiceFactory, Depends(get_services)]
DbSession = Annotated[Session, Depends(get_session)]


@router.post("", status_code=202)
def upload_document(
    file: UploadFile,
    owner_id: Owner,
    user: Annotated[AuthUser, Depends(current_user)],
    settings: Annotated[Settings, Depends(get_settings_dep)],
    services: Services,
    session: DbSession,
) -> UploadResponse:
    """Accept a PDF. Processing continues in the background; poll GET /documents/{id}.

    Administrators (ADMIN_EMAILS) get the larger size and page limits, for the rulebooks."""
    usage = services.usage_service(session)
    admin = is_admin_email(user.email, settings)
    uploaded = services.upload_service(session, admin=admin).upload(
        owner_id=owner_id,
        filename=file.filename,
        stream=file.file,
        admit=lambda: usage.check_upload(owner_id),
    )
    if not uploaded.duplicate:
        usage.record_upload(owner_id)
    return uploaded


@router.get("")
def list_documents(owner_id: Owner, services: Services, session: DbSession) -> list[DocumentView]:
    return services.document_service(session).list_documents(owner_id=owner_id)


@router.post("/{document_id}/search")
def search_document(
    document_id: uuid.UUID,
    body: SearchRequest,
    owner_id: Owner,
    services: Services,
    session: DbSession,
) -> SearchResponse:
    """Return the most relevant chunks with scores. Also used to inspect retrieval quality."""
    return services.search_service(session).search(
        owner_id=owner_id,
        document_id=document_id,
        query=body.query,
        top_k=body.top_k,
        mode=body.mode,
    )


@router.get("/{document_id}")
def get_document(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> DocumentView:
    return services.document_service(session).get(owner_id=owner_id, document_id=document_id)


@router.get("/{document_id}/topics")
def get_topics(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> TopicsView:
    """Headings from the document itself, offered as starter questions."""
    topics = services.document_service(session).topics(owner_id=owner_id, document_id=document_id)
    return TopicsView(topics=topics)


@router.get("/{document_id}/pages/{page}")
def get_page(
    document_id: uuid.UUID, page: int, owner_id: Owner, services: Services, session: DbSession
) -> PageView:
    """One whole page, to compare a rule or a fact with where it was found."""
    return services.document_service(session).page(
        owner_id=owner_id, document_id=document_id, page=page
    )


@router.delete("/{document_id}", status_code=204)
def delete_document(
    document_id: uuid.UUID, owner_id: Owner, services: Services, session: DbSession
) -> Response:
    """Remove a document together with its chunks, chats and stored file."""
    services.document_service(session).delete(owner_id=owner_id, document_id=document_id)
    return Response(status_code=204)
