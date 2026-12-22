"""Composition root: builds concrete implementations from settings and wires services.

This is the only module that knows which implementation backs each protocol.
"""

from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.core.breaker import CircuitBreaker
from app.core.config import Settings
from app.core.errors import ProviderNotConfigured
from app.identity.google import GoogleIdTokenVerifier
from app.llm.base import LLMClient
from app.llm.gemini_client import GeminiLLMClient
from app.rag.chunker import SectionChunker
from app.rag.gemini_embedder import GeminiEmbedder
from app.rag.pdf_loader import PyMuPdfLoader
from app.rag.ports import Embedder
from app.repositories.documents import DocumentRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.retrieval import PgChunkReader, PgHybridRetriever
from app.services.admin import AdminService
from app.services.auth import AuthPolicy, AuthService, GoogleVerifier
from app.services.chat import ChatService
from app.services.documents import DocumentService
from app.services.grounding import ContextProvider
from app.services.idempotency import IdempotencyService
from app.services.ingestion import IngestionProcessor
from app.services.intent import IntentClassifier
from app.services.letters import LetterResponder
from app.services.outbox_relay import OutboxRelay
from app.services.qa import QAResponder
from app.services.search import SearchService
from app.services.smalltalk import SmallTalkResponder
from app.services.upload import UploadLimits, UploadService
from app.services.usage import UsageLimits, UsageService
from app.services.worker import IngestionWorker
from app.storage.local import LocalFileStorage
from app.storage.ports import FileStorage
from app.storage.s3 import S3FileStorage


def build_storage(settings: Settings) -> FileStorage:
    if settings.storage_backend == "s3" and settings.s3_bucket:  # Settings requires the bucket
        secret = settings.s3_secret_access_key
        return S3FileStorage(
            bucket=settings.s3_bucket,
            prefix=settings.s3_prefix,
            endpoint_url=settings.s3_endpoint_url,
            region=settings.s3_region,
            access_key_id=settings.s3_access_key_id,
            secret_access_key=secret.get_secret_value() if secret else None,
        )
    return LocalFileStorage(Path(settings.upload_dir))


def upload_limits(settings: Settings, *, admin: bool) -> UploadLimits:
    """Administrators upload the rulebooks, so their limits are the larger ones."""
    if admin:
        return UploadLimits(
            max_bytes=settings.admin_max_upload_mb * 1024 * 1024,
            max_pages=settings.admin_max_pdf_pages,
            max_queued_jobs=settings.job_queue_max,
        )
    return UploadLimits(
        max_bytes=settings.max_upload_mb * 1024 * 1024,
        max_pages=settings.max_pdf_pages,
        max_queued_jobs=settings.job_queue_max,
    )


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "gemini":
        if (
            settings.gemini_api_key is None
            or not settings.gemini_embedding_model
            or settings.embedding_dim is None
        ):
            raise ProviderNotConfigured("Gemini embedding settings are incomplete.")
        return GeminiEmbedder(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_embedding_model,
            dimension=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.embedding_max_retries,
            retry_base_delay=settings.embedding_retry_base_seconds,
            retry_max_delay=settings.embedding_retry_max_seconds,
            base_url=settings.gemini_api_base_url,
        )
    raise ProviderNotConfigured("The local embedding provider is not implemented yet.")


def build_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "gemini":
        if settings.gemini_api_key is None or not settings.gemini_model:
            raise ProviderNotConfigured("Gemini LLM settings are incomplete.")
        return GeminiLLMClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            base_url=settings.gemini_api_base_url,
            breaker=CircuitBreaker(
                failure_threshold=settings.llm_breaker_failures,
                reset_seconds=settings.llm_breaker_reset_seconds,
            ),
        )
    raise ProviderNotConfigured("The Claude provider is not implemented yet.")


class Container:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        embedder: Embedder | None = None,
        llm: LLMClient | None = None,
        google: GoogleVerifier | None = None,
        storage: FileStorage | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self.llm = llm or build_llm(settings)
        self.google: GoogleVerifier | None = google or (
            GoogleIdTokenVerifier(settings.google_client_id) if settings.google_client_id else None
        )
        self.storage = storage or build_storage(settings)
        # The worker accepts the largest documents anyone may upload; uploads check each
        # person's own limit before a document is stored.
        self.loader = PyMuPdfLoader(
            max_pages=settings.admin_max_pdf_pages,
            min_extracted_chars=settings.min_extracted_chars,
        )
        self.chunker = SectionChunker(
            chunk_size=settings.chunk_size_chars, overlap=settings.chunk_overlap_chars
        )
        self.embedder = embedder or build_embedder(settings)
        self.processor = IngestionProcessor(
            session_factory=session_factory,
            storage=self.storage,
            loader=self.loader,
            chunker=self.chunker,
            embedder=self.embedder,
            max_attempts=settings.job_max_attempts,
        )
        self.worker = IngestionWorker(
            session_factory=session_factory,
            processor=self.processor,
            poll_seconds=settings.worker_poll_seconds,
            stale_seconds=settings.job_stale_seconds,
            max_attempts=settings.job_max_attempts,
            # No consumers yet: the corpus (cache invalidation, impact analysis) adds the first.
            relay=OutboxRelay(
                session_factory=session_factory, max_attempts=settings.outbox_max_attempts
            ),
            outbox_retention_days=settings.outbox_retention_days,
            interactive_threads=settings.worker_interactive_threads,
            bulk_threads=settings.worker_bulk_threads,
            bulk_min_pages=settings.bulk_min_pages,
            max_running_per_owner=settings.job_max_running_per_owner,
        )

    def upload_service(self, session: Session, *, admin: bool = False) -> UploadService:
        return UploadService(
            session=session,
            storage=self.storage,
            inspector=self.loader,
            queue=PostgresJobQueue(session),
            limits=upload_limits(self._settings, admin=admin),
        )

    def auth_service(self, session: Session) -> AuthService:
        s = self._settings
        return AuthService(
            session=session,
            google=self.google,
            policy=AuthPolicy(
                password_min_length=s.password_min_length,
                session_ttl_days=s.session_ttl_days,
                login_failures_per_email=s.limit_login_failures_per_email,
                login_failures_per_ip=s.limit_login_failures_per_ip,
                signups_per_ip_per_hour=s.limit_signups_per_ip_per_hour,
            ),
        )

    def admin_service(self, session: Session) -> AdminService:
        return AdminService(session)

    def usage_service(self, session: Session) -> UsageService:
        s = self._settings
        return UsageService(
            session=session,
            limits=UsageLimits(
                chat_per_minute=s.limit_chat_per_minute,
                chat_per_day=s.limit_chat_per_day,
                uploads_per_day=s.limit_uploads_per_day,
                max_documents=s.limit_max_documents,
            ),
        )

    def idempotency_service(self, session: Session) -> IdempotencyService:
        return IdempotencyService(
            session,
            lease_seconds=self._settings.idempotency_lease_seconds,
            ttl_hours=self._settings.idempotency_ttl_hours,
        )

    def document_service(self, session: Session) -> DocumentService:
        return DocumentService(session, self.storage)

    def search_service(self, session: Session) -> SearchService:
        return SearchService(
            session=session,
            embedder=self.embedder,
            retriever_factory=lambda s: PgHybridRetriever(s, self.embedder),
            default_top_k=self._settings.retrieval_top_k,
        )

    def chat_service(self, session: Session) -> ChatService:
        provider = ContextProvider(
            retriever=PgHybridRetriever(session, self.embedder),
            top_k=self._settings.retrieval_top_k,
            min_similarity=self._settings.retrieval_min_score,
            context_max_tokens=self._settings.context_max_tokens,
            neighbours=PgChunkReader(session),
            expand_top=self._settings.retrieval_expand_top,
            neighbour_window=self._settings.retrieval_neighbour_window,
        )
        return ChatService(
            session=session,
            embedder=self.embedder,
            classifier=IntentClassifier(llm=self.llm),
            qa=QAResponder(
                provider=provider, llm=self.llm, temperature=self._settings.llm_temperature_qa
            ),
            letters=LetterResponder(
                provider=provider, llm=self.llm, temperature=self._settings.llm_temperature_letter
            ),
            small_talk=SmallTalkResponder(
                documents=DocumentRepository(session), usage=self.usage_service(session)
            ),
        )
