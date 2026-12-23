"""Composition root: builds concrete implementations from settings and wires services.

This is the only module that knows which implementation backs each protocol.
"""

import logging
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.core.breaker import CircuitBreaker
from app.core.config import Settings
from app.core.errors import ProviderNotConfigured, StorageUnavailable
from app.core.logging import register_secret
from app.core.sarvam import SarvamApi
from app.db.models import LIBRARY_OWNER
from app.identity.google import GoogleIdTokenVerifier
from app.llm.base import LLMClient
from app.llm.gemini_client import GeminiLLMClient
from app.llm.sarvam_client import SarvamLLMClient
from app.rag.chunker import SectionChunker
from app.rag.gemini_embedder import GeminiEmbedder
from app.rag.gemini_keys import GeminiCredential, GeminiKeyManager
from app.rag.library import BookPages, LibraryBook, read_library
from app.rag.pdf_loader import PyMuPdfLoader
from app.rag.ports import Embedder
from app.rag.sarvam_embedder import SarvamEmbedder
from app.repositories.documents import DocumentRepository
from app.repositories.jobs import PostgresJobQueue
from app.repositories.retrieval import PgChunkReader, PgHybridRetriever
from app.services.admin import AdminService
from app.services.auth import AuthPolicy, AuthService, GoogleVerifier
from app.services.book_reader import Book, BookReader
from app.services.chat import ChatService
from app.services.documents import DocumentService
from app.services.drafting import DraftingService
from app.services.formats import FormatPicker
from app.services.grounding import ContextProvider
from app.services.idempotency import IdempotencyService
from app.services.ingestion import IngestionProcessor
from app.services.intent import IntentClassifier
from app.services.letters import LetterResponder
from app.services.library import LibraryLoader
from app.services.outbox_relay import OutboxRelay
from app.services.qa import QAResponder
from app.services.rulebook import Rulebook, laws_in
from app.services.search import SearchService
from app.services.smalltalk import SmallTalkResponder
from app.services.storage_cleanup import StorageCleanup, StorageReconciler
from app.services.upload import UploadLimits, UploadService
from app.services.usage import UsageLimits, UsageService
from app.services.worker import IngestionWorker
from app.storage.gcs import GcsFileStorage
from app.storage.local import LocalFileStorage
from app.storage.ports import CheckableStorage, FileStorage
from app.storage.s3 import S3FileStorage

logger = logging.getLogger("app.container")


def s3_region(settings: Settings) -> str | None:
    """Cloudflare R2 signs with the region "auto"; use it when R2 is named without a region."""
    endpoint = settings.s3_endpoint_url or ""
    if not settings.s3_region and endpoint.rstrip("/").endswith(".r2.cloudflarestorage.com"):
        return "auto"
    return settings.s3_region


def build_storage(settings: Settings) -> FileStorage:
    if settings.storage_backend == "s3" and settings.s3_bucket:  # Settings requires the bucket
        stored_secret = settings.s3_secret_access_key
        secret = stored_secret.get_secret_value() if stored_secret else None
        register_secret(secret)
        checksums = settings.s3_checksums
        if checksums == "auto":
            checksums = "when_required" if settings.s3_endpoint_url else "when_supported"
        return S3FileStorage(
            bucket=settings.s3_bucket,
            prefix=settings.s3_prefix,
            endpoint_url=settings.s3_endpoint_url,
            region=s3_region(settings),
            access_key_id=settings.s3_access_key_id,
            secret_access_key=secret,
            addressing_style=settings.s3_addressing_style,
            checksums=checksums,
            connect_timeout=settings.s3_connect_timeout_seconds,
            read_timeout=settings.s3_read_timeout_seconds,
            max_attempts=settings.s3_max_attempts,
        )
    if settings.storage_backend == "gcs" and settings.gcs_bucket:  # Settings requires the bucket
        return GcsFileStorage(
            bucket=settings.gcs_bucket,
            prefix=settings.gcs_prefix,
            project=settings.gcs_project,
            credentials_file=settings.gcs_credentials_file,
            endpoint_url=settings.gcs_endpoint_url,
            anonymous=settings.gcs_anonymous,
            connect_timeout=settings.gcs_connect_timeout_seconds,
            read_timeout=settings.gcs_read_timeout_seconds,
            retry_seconds=settings.gcs_retry_seconds,
        )
    return LocalFileStorage(Path(settings.upload_dir))


def checkable(storage: FileStorage) -> CheckableStorage | None:
    """The cloud stores can check their own access and privacy; local disk cannot."""
    return storage if isinstance(storage, S3FileStorage | GcsFileStorage) else None


def check_storage_on_start(settings: Settings, storage: FileStorage) -> None:
    """In production, refuse to run against a bucket an unsigned request can read from.
    An unreachable store only logs a warning: requests then fail with STORAGE_UNAVAILABLE and
    the worker retries, which is better than a restart loop."""
    store = checkable(storage)
    if not (settings.environment == "production" and settings.storage_require_private and store):
        return
    try:
        result = store.check()
    except StorageUnavailable as exc:
        logger.warning("storage_check_failed", extra={"ctx": {"reason": exc.reason}})
        return
    if result.publicly_readable:
        raise RuntimeError(
            "The storage bucket is publicly readable. Make it private (see DEPLOY.md), "
            "or set STORAGE_REQUIRE_PRIVATE=false to override."
        )
    if result.publicly_readable is None:
        logger.warning("storage_privacy_unknown", extra={"ctx": {"bucket": "configured"}})
    if result.soft_delete_days:
        # Not refused: keeping deleted files recoverable for a while can be a deliberate choice.
        logger.warning(
            "storage_soft_delete_on",
            extra={"ctx": {"days": result.soft_delete_days, "see": "DEPLOY.md, soft delete"}},
        )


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


def gemini_credentials(settings: Settings) -> list[GeminiCredential]:
    """The keys that share the embedding work: the numbered ones, or else GEMINI_API_KEY.

    A key pasted into two slots is used once, with a warning: counted twice, it would look like
    two projects with a quota each."""
    first_use: dict[str, str] = {}
    credentials: list[GeminiCredential] = []
    for key in settings.gemini_project_keys:
        name, api_key = f"GEMINI_API_KEY_{key.number}", key.api_key.get_secret_value()
        if api_key in first_use:
            logger.warning(
                "gemini_key_repeated",
                extra={"ctx": {"ignored": name, "same_as": first_use[api_key]}},
            )
            continue
        first_use[api_key] = name
        project = key.project or f"project-{key.number}"
        credentials.append(GeminiCredential(name=name, project=project, api_key=api_key))
    if not credentials and settings.gemini_api_key is not None:
        credentials = [
            GeminiCredential(
                name="GEMINI_API_KEY",
                project="default",
                api_key=settings.gemini_api_key.get_secret_value(),
            )
        ]
    for credential in credentials:
        register_secret(credential.api_key)
    return credentials


def sarvam_api(settings: Settings) -> SarvamApi:
    if settings.sarvam_api_key is None or not settings.sarvam_api_base_url:
        raise ProviderNotConfigured("Sarvam settings are incomplete.")
    api_key = settings.sarvam_api_key.get_secret_value().strip()
    register_secret(api_key)
    return SarvamApi(
        api_key=api_key,
        base_url=settings.sarvam_api_base_url,
        timeout_seconds=settings.llm_timeout_seconds,
    )


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "gemini":
        credentials = gemini_credentials(settings)
        if not credentials or not settings.gemini_embedding_model or settings.embedding_dim is None:
            raise ProviderNotConfigured("Gemini embedding settings are incomplete.")
        return GeminiEmbedder(
            keys=GeminiKeyManager(
                credentials,
                texts_per_minute=settings.embedding_texts_per_minute,
                daily_cooldown_seconds=settings.job_quota_pause_minutes * 60,
            ),
            model=settings.gemini_embedding_model,
            dimension=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.embedding_max_retries,
            retry_base_delay=settings.embedding_retry_base_seconds,
            retry_max_delay=settings.embedding_retry_max_seconds,
            base_url=settings.gemini_api_base_url,
        )
    if settings.embedding_provider == "sarvam":
        if not settings.sarvam_embedding_model or settings.embedding_dim is None:
            raise ProviderNotConfigured("Sarvam embedding settings are incomplete.")
        return SarvamEmbedder(
            api=sarvam_api(settings),
            model=settings.sarvam_embedding_model,
            dimension=settings.embedding_dim,
            batch_size=settings.embedding_batch_size,
            requests_per_minute=settings.sarvam_embedding_requests_per_minute,
            max_retries=settings.embedding_max_retries,
            query_max_retries=settings.llm_max_retries,
            retry_base_delay=settings.embedding_retry_base_seconds,
            retry_max_delay=settings.embedding_retry_max_seconds,
        )
    raise ProviderNotConfigured("The local embedding provider is not implemented yet.")


def _breaker(settings: Settings) -> CircuitBreaker:
    return CircuitBreaker(
        failure_threshold=settings.llm_breaker_failures,
        reset_seconds=settings.llm_breaker_reset_seconds,
    )


def build_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider == "gemini":
        if settings.gemini_api_key is None or not settings.gemini_model:
            raise ProviderNotConfigured("Gemini LLM settings are incomplete.")
        register_secret(settings.gemini_api_key.get_secret_value())
        return GeminiLLMClient(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            base_url=settings.gemini_api_base_url,
            breaker=_breaker(settings),
        )
    if settings.llm_provider == "sarvam":
        if not settings.sarvam_model:
            raise ProviderNotConfigured("Sarvam LLM settings are incomplete.")
        effort = settings.sarvam_reasoning_effort
        return SarvamLLMClient(
            api=sarvam_api(settings),
            model=settings.sarvam_model,
            max_output_tokens=settings.sarvam_max_output_tokens,
            reasoning_effort=None if effort == "off" else effort,
            max_retries=settings.llm_max_retries,
            breaker=_breaker(settings),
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
        books: Sequence[LibraryBook] | None = None,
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
        if books is None:
            books = read_library() if settings.library_enabled else []
        self.library = LibraryLoader(
            session_factory=session_factory, embedder=self.embedder, books=books
        )
        sections = {book.document_id: book.sections() for book in books}
        self._books = [
            Book(
                b.document_id,
                b.filename,
                tuple(sections[b.document_id]),
                b.provisions(),
                b.passages(),
            )
            for b in books
        ]
        self._laws = laws_in({book.filename: sections[book.document_id] for book in books})
        self._book_pages = BookPages(books)
        self._book_topics = {book.document_id: book.topics for book in books}
        self.processor = IngestionProcessor(
            session_factory=session_factory,
            storage=self.storage,
            loader=self.loader,
            chunker=self.chunker,
            embedder=self.embedder,
            max_attempts=settings.job_max_attempts,
            embed_part_size=settings.embedding_batch_size,
            quota_pause_seconds=settings.job_quota_pause_minutes * 60,
            quota_give_up_seconds=settings.job_quota_give_up_days * 86400,
        )
        self.worker = IngestionWorker(
            session_factory=session_factory,
            processor=self.processor,
            poll_seconds=settings.worker_poll_seconds,
            stale_seconds=settings.job_stale_seconds,
            max_attempts=settings.job_max_attempts,
            # Removing a deleted document's file is retried here until the store accepts it.
            relay=OutboxRelay(
                session_factory=session_factory,
                consumers=[StorageCleanup(self.storage)],
                max_attempts=settings.outbox_max_attempts,
            ),
            reconciler=StorageReconciler(
                session_factory=session_factory,
                storage=self.storage,
                grace_hours=settings.storage_orphan_grace_hours,
            ),
            reconcile_hours=settings.storage_reconcile_hours,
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

    def drafting_service(self, session: Session) -> DraftingService:
        # Extraction copies facts; it must not vary between runs.
        return DraftingService(
            session=session, llm=self.llm, temperature=0.0, rulebook=self._rulebook(session)
        )

    def _book_reader(self, session: Session) -> BookReader:
        return BookReader(
            retriever=PgHybridRetriever(session, self.embedder),
            neighbours=PgChunkReader(session),
            llm=self.llm,
            books=self._books,
            owner_id=LIBRARY_OWNER,
            max_tokens=self._settings.book_context_max_tokens,
        )

    def _rulebook(self, session: Session) -> Rulebook:
        return Rulebook(reader=self._book_reader(session), laws=self._laws, llm=self.llm)

    def document_service(self, session: Session) -> DocumentService:
        return DocumentService(
            session, self.storage, book_topics=self._book_topics, book_pages=self._book_pages
        )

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
            books=self._book_reader(session),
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
                documents=DocumentRepository(session),
                usage=self.usage_service(session),
                laws={book.id: book.laws for book in self._books},
            ),
            formats=FormatPicker(llm=self.llm),
            drafting=self.drafting_service(session),
            rulebook=self._rulebook(session),
            book_topics=self._book_topics,
        )
