"""The seam between the API layer and the composition root.

Routes ask this factory for ready-built services; app.container implements it.
"""

from typing import Protocol

from sqlalchemy.orm import Session

from app.services.admin import AdminService
from app.services.auth import AuthService
from app.services.chat import ChatService
from app.services.documents import DocumentService
from app.services.drafting import DraftingService
from app.services.idempotency import IdempotencyService
from app.services.search import SearchService
from app.services.upload import UploadService
from app.services.usage import UsageService


class ServiceFactory(Protocol):
    def upload_service(self, session: Session, *, admin: bool = False) -> UploadService: ...

    def document_service(self, session: Session) -> DocumentService: ...

    def search_service(self, session: Session) -> SearchService: ...

    def chat_service(self, session: Session) -> ChatService: ...

    def auth_service(self, session: Session) -> AuthService: ...

    def usage_service(self, session: Session) -> UsageService: ...

    def admin_service(self, session: Session) -> AdminService: ...

    def idempotency_service(self, session: Session) -> IdempotencyService: ...

    def drafting_service(self, session: Session) -> DraftingService: ...
