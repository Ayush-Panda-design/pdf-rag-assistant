"""Application settings: the single place configuration is read from the environment."""

import re
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import AliasChoices, BaseModel, Field, SecretStr, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    EnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

_NUMBERED_KEY = re.compile(r"gemini_api_key_(\d+)", re.IGNORECASE)


class GeminiProjectKey(BaseModel):
    """One GEMINI_API_KEY_<n>. Each counts as its own Google project unless GEMINI_PROJECT_<n>
    says otherwise."""

    number: int
    api_key: SecretStr
    project: str | None = None


class _NumberedGeminiKeys(PydanticBaseSettingsSource):
    """Collects GEMINI_API_KEY_1, _2, ... which cannot be declared as fields: any number may
    be set. The environment wins over the .env file, as for every other setting."""

    def __init__(
        self, settings_cls: type[BaseSettings], *sources: PydanticBaseSettingsSource
    ) -> None:
        super().__init__(settings_cls)
        self._values: dict[str, str] = {}
        for source in reversed(sources):
            if isinstance(source, EnvSettingsSource):
                self._values.update(
                    {k.lower(): v.strip() for k, v in source.env_vars.items() if v and v.strip()}
                )

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # everything is read in __call__

    def __call__(self) -> dict[str, Any]:
        numbers = sorted(int(m[1]) for k in self._values if (m := _NUMBERED_KEY.fullmatch(k)))
        keys = [
            {
                "number": n,
                "api_key": self._values[f"gemini_api_key_{n}"],
                "project": self._values.get(f"gemini_project_{n}"),
            }
            for n in numbers
        ]
        return {"gemini_project_keys": keys} if keys else {}


class Settings(BaseSettings):
    """All configuration comes from environment variables or a local .env file.

    Empty values count as unset. A missing required value stops startup with a clear message.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,  # a startup error must not print the keys it was given
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: str
    cors_origins: str = ""
    # Comma-separated sign-in emails that may open the admin dashboard. Empty = nobody.
    admin_emails: str = ""
    # "session": people sign in and every request needs a valid session cookie.
    # "demo": every request belongs to one fixed owner. Refused in production.
    auth_mode: Literal["session", "demo"] = "session"
    demo_owner_id: str = "demo-owner"
    session_cookie_name: str = "pdfrag_session"
    session_ttl_days: int = Field(default=30, gt=0)
    cookie_secure: bool = False  # must be true when the site is served over HTTPS
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    trust_proxy_headers: bool = False  # read the client address from X-Forwarded-For
    google_client_id: str | None = None  # a public id; sign-in with Google is off without it
    password_min_length: int = Field(default=8, ge=6)

    # Per-user limits. Every value can be changed without touching code.
    limit_chat_per_minute: int = Field(default=10, gt=0)
    limit_chat_per_day: int = Field(default=100, gt=0)
    limit_uploads_per_day: int = Field(default=10, gt=0)
    limit_max_documents: int = Field(default=25, gt=0)
    limit_login_failures_per_email: int = Field(default=8, gt=0)  # per 15 minutes
    limit_login_failures_per_ip: int = Field(default=40, gt=0)  # per 15 minutes
    limit_signups_per_ip_per_hour: int = Field(default=10, gt=0)

    llm_provider: Literal["gemini", "claude", "sarvam"] = "gemini"
    gemini_api_key: SecretStr | None = None
    # GEMINI_API_KEY_<n>: keys of different Google projects that share the embedding work.
    # GEMINI_PROJECT_<n> is optional; the same name on two keys makes them share one quota.
    # Without numbered keys GEMINI_API_KEY does it. Chat uses GEMINI_API_KEY, or the first
    # numbered key when that is not set.
    gemini_project_keys: list[GeminiProjectKey] = Field(default_factory=list)
    gemini_api_base_url: str | None = None
    gemini_model: str | None = None
    anthropic_api_key: SecretStr | None = None
    anthropic_api_base_url: str | None = None
    claude_model: str | None = None
    # Sarvam: a key serves both chat and embeddings. Several can be given, separated by commas:
    # when one is out of credits or refused, the next is used.
    sarvam_api_key: SecretStr | None = None
    sarvam_api_base_url: str | None = None
    sarvam_model: str | None = None
    # How much the model thinks before it answers. Thinking is billed as output and counts
    # towards the limit below, so a long think can cut the answer off. Sarvam's own model is
    # switched off with "off"; some other models it hosts want "none" for the same thing.
    sarvam_reasoning_effort: Literal["off", "none", "low", "medium", "high", "max"] = "off"
    # Longest reply to ask for. The entry plan allows 4096; a higher plan allows more.
    sarvam_max_output_tokens: int = Field(default=4096, gt=0)
    llm_timeout_seconds: float = Field(default=60, gt=0)
    llm_max_retries: int = Field(default=3, ge=0)
    # Consecutive failed model calls (after retries) that open the circuit breaker, and how long
    # it stays open before one trial call is let through.
    llm_breaker_failures: int = Field(default=5, gt=0)
    llm_breaker_reset_seconds: float = Field(default=30.0, gt=0)
    llm_temperature_qa: float = Field(default=0.0, ge=0, le=2)
    llm_temperature_letter: float = Field(default=0.2, ge=0, le=2)

    embedding_provider: Literal["gemini", "local", "sarvam"] = "gemini"
    gemini_embedding_model: str | None = None
    sarvam_embedding_model: str | None = None
    # Requests (not texts) per minute while processing documents; 0 = no limit. Pay as you go
    # allows 120; 100 leaves room for questions.
    sarvam_embedding_requests_per_minute: int = Field(default=100, ge=0)
    embedding_dim: int | None = Field(default=None, gt=0)
    embedding_batch_size: int = Field(default=30, gt=0)
    # Texts per minute sent to each project while processing documents; 0 = no limit. Gemini
    # counts each text as a request and the free tier allows about 100 a minute; 90 leaves room
    # for questions.
    embedding_texts_per_minute: int = Field(default=90, ge=0)
    # Embedding quotas are per minute, so waits must be long enough to span a reset.
    embedding_max_retries: int = Field(default=6, ge=0)
    embedding_retry_base_seconds: float = Field(default=5.0, gt=0)
    embedding_retry_max_seconds: float = Field(default=60.0, gt=0)

    # Where uploaded files and job checkpoints live. "local" is one directory, so the API and
    # the worker must share a disk; "s3" is any S3-compatible store (S3, R2, B2, MinIO);
    # "gcs" is Google Cloud Storage. One store per deployment; API and worker must match.
    storage_backend: Literal["local", "s3", "gcs"] = "local"
    upload_dir: str = "./data/uploads"
    s3_bucket: str | None = None
    s3_prefix: str = ""
    s3_endpoint_url: str | None = None  # empty for AWS; the provider's URL for R2, B2, MinIO
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    # "auto" is virtual-hosted addresses for AWS; MinIO usually needs "path".
    s3_addressing_style: Literal["auto", "path", "virtual"] = "auto"
    # Upload checksums: "auto" sends them on AWS and only where required elsewhere, since
    # some S3-compatible stores reject the CRC checksums newer clients send by default.
    s3_checksums: Literal["auto", "when_supported", "when_required"] = "auto"
    s3_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    s3_read_timeout_seconds: float = Field(default=60.0, gt=0)
    s3_max_attempts: int = Field(default=5, ge=1)
    # Google Cloud Storage. Credentials: the attached service account (Cloud Run, GKE) or a
    # key file (GCS_CREDENTIALS_FILE, or the library's GOOGLE_APPLICATION_CREDENTIALS).
    gcs_bucket: str | None = None
    gcs_prefix: str = ""
    gcs_project: str | None = None
    gcs_credentials_file: str | None = None
    gcs_endpoint_url: str | None = None  # only for an emulator
    gcs_anonymous: bool = False  # only for an emulator: send no credentials
    gcs_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    gcs_read_timeout_seconds: float = Field(default=60.0, gt=0)
    gcs_retry_seconds: float = Field(default=120.0, gt=0)  # keep retrying a call this long
    # In production the API and worker refuse to start if a request without credentials can
    # read a stored object (the bucket is public). S3_REQUIRE_PRIVATE is the earlier name.
    storage_require_private: bool = Field(
        default=True,
        validation_alias=AliasChoices("storage_require_private", "s3_require_private"),
    )
    # The worker compares stored objects with the database this often and removes objects no
    # document or running job refers to, if older than the grace period. 0 turns it off.
    storage_reconcile_hours: float = Field(default=24.0, ge=0)
    storage_orphan_grace_hours: float = Field(default=6.0, gt=0)
    # Upload limits for everyone, and the larger ones for administrators (ADMIN_EMAILS), who
    # upload the rulebooks: a scanned manual is hundreds of pages and close to 100 MB.
    max_upload_mb: int = Field(default=20, gt=0)
    max_pdf_pages: int = Field(default=300, gt=0)
    admin_max_upload_mb: int = Field(default=200, gt=0)
    admin_max_pdf_pages: int = Field(default=1500, gt=0)
    chunk_size_chars: int = Field(default=800, gt=0)
    chunk_overlap_chars: int = Field(default=120, ge=0)
    # In a manual of thousands of chunks the right one is often ranked just below the first few.
    retrieval_top_k: int = Field(default=12, gt=0)
    retrieval_min_score: float | None = None
    context_max_tokens: int = Field(default=7000, gt=0)
    # A built-in rule book is read more widely: whole provisions of every law that may apply.
    book_context_max_tokens: int = Field(default=12000, gt=0)
    # Text around the best hits is added to the context so lists and syllabi come back whole.
    retrieval_expand_top: int = Field(default=3, ge=0)
    retrieval_neighbour_window: int = Field(default=1, ge=0)
    min_extracted_chars: int = Field(default=100, ge=0)

    # The worker runs inside the API process (WORKER_ENABLED=true, the free single-service
    # deploy) or as its own process (`python -m app.worker`, with WORKER_ENABLED=false on the API).
    worker_enabled: bool = True
    # Books shipped in app/library are put in the database at startup and shown to everyone.
    library_enabled: bool = True
    worker_poll_seconds: float = Field(default=2.0, gt=0)
    # Two lanes, so one long document cannot hold up everyone else's: interactive threads take
    # only documents below BULK_MIN_PAGES; bulk threads take anything, oldest first.
    worker_interactive_threads: int = Field(default=1, ge=1)
    worker_bulk_threads: int = Field(default=1, ge=0)
    bulk_min_pages: int = Field(default=100, gt=0)
    # Jobs one person may have running at once; the rest wait their turn (fair share).
    job_max_running_per_owner: int = Field(default=2, gt=0)
    # Waiting jobs above which new uploads are refused with a retry time (backpressure).
    job_queue_max: int = Field(default=500, gt=0)
    db_pool_size: int = Field(default=5, gt=0)
    job_max_attempts: int = Field(default=3, gt=0)
    job_stale_seconds: int = Field(default=300, gt=0)
    # When the AI provider's daily quota is spent, a document waits this long before trying
    # again, and is given up on after this many days without any progress.
    job_quota_pause_minutes: int = Field(default=60, gt=0)
    job_quota_give_up_days: int = Field(default=14, gt=0)
    # Outbox delivery: attempts before an event is dead-lettered, and how long delivered events
    # and the consumers' dedup records are kept.
    outbox_max_attempts: int = Field(default=8, gt=0)
    outbox_retention_days: int = Field(default=7, gt=0)
    # Repeated POSTs with the same Idempotency-Key: how long the first result is kept, and how
    # long a request may run before a retry may take it over.
    idempotency_ttl_hours: int = Field(default=24, gt=0)
    idempotency_lease_seconds: int = Field(default=120, gt=0)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_email_list(self) -> list[str]:
        return [e.strip().lower() for e in self.admin_emails.split(",") if e.strip()]

    @property
    def sarvam_api_keys(self) -> list[str]:
        """The Sarvam keys in the order they are used, each once."""
        given = self.sarvam_api_key.get_secret_value() if self.sarvam_api_key else ""
        return list(dict.fromkeys(k.strip() for k in given.split(",") if k.strip()))

    @model_validator(mode="after")
    def _require_selected_providers(self) -> "Settings":
        missing: list[str] = []
        if self.gemini_api_key is None and self.gemini_project_keys:
            self.gemini_api_key = self.gemini_project_keys[0].api_key
        if self.llm_provider == "gemini":
            if self.gemini_api_key is None:
                missing.append("GEMINI_API_KEY")
            if not self.gemini_model:
                missing.append("GEMINI_MODEL")
        elif self.llm_provider == "sarvam":
            if not self.sarvam_model:
                missing.append("SARVAM_MODEL")
        else:
            if self.anthropic_api_key is None:
                missing.append("ANTHROPIC_API_KEY")
            if not self.claude_model:
                missing.append("CLAUDE_MODEL")
        if self.embedding_provider == "gemini":
            if self.gemini_api_key is None and "GEMINI_API_KEY" not in missing:
                missing.append("GEMINI_API_KEY")
            if not self.gemini_embedding_model:
                missing.append("GEMINI_EMBEDDING_MODEL")
        elif self.embedding_provider == "sarvam" and not self.sarvam_embedding_model:
            missing.append("SARVAM_EMBEDDING_MODEL")
        if "sarvam" in (self.llm_provider, self.embedding_provider):
            if not self.sarvam_api_keys:
                missing.append("SARVAM_API_KEY")
            if not self.sarvam_api_base_url:
                missing.append("SARVAM_API_BASE_URL")
        if self.embedding_dim is None:
            missing.append("EMBEDDING_DIM")
        if missing:
            raise ValueError("Missing required configuration: " + ", ".join(missing))
        if self.sarvam_api_base_url:
            sarvam = urlparse(self.sarvam_api_base_url)
            if sarvam.scheme not in ("https", "http") or not sarvam.netloc:
                raise ValueError("SARVAM_API_BASE_URL must be a full address starting with https")
            if self.environment == "production" and sarvam.scheme != "https":
                raise ValueError("SARVAM_API_BASE_URL must use https when ENVIRONMENT=production")
        if self.storage_backend == "s3" and not self.s3_bucket:
            raise ValueError("STORAGE_BACKEND=s3 requires S3_BUCKET")
        if self.storage_backend == "gcs" and not self.gcs_bucket:
            raise ValueError("STORAGE_BACKEND=gcs requires GCS_BUCKET")
        if self.environment == "production" and (self.gcs_anonymous or self.gcs_endpoint_url):
            raise ValueError("GCS_ANONYMOUS and GCS_ENDPOINT_URL are for an emulator only")
        if self.s3_endpoint_url:
            endpoint = urlparse(self.s3_endpoint_url)
            if endpoint.scheme not in ("https", "http") or not endpoint.netloc:
                raise ValueError("S3_ENDPOINT_URL must be a full address starting with https")
            if self.environment == "production" and endpoint.scheme != "https":
                raise ValueError("S3_ENDPOINT_URL must use https when ENVIRONMENT=production")
        if self.admin_max_upload_mb < self.max_upload_mb:
            raise ValueError("ADMIN_MAX_UPLOAD_MB must not be smaller than MAX_UPLOAD_MB")
        if self.admin_max_pdf_pages < self.max_pdf_pages:
            raise ValueError("ADMIN_MAX_PDF_PAGES must not be smaller than MAX_PDF_PAGES")
        if self.chunk_overlap_chars >= self.chunk_size_chars:
            raise ValueError("CHUNK_OVERLAP_CHARS must be smaller than CHUNK_SIZE_CHARS")
        if self.environment == "production" and self.auth_mode == "demo":
            raise ValueError("AUTH_MODE=demo is not allowed when ENVIRONMENT=production")
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("COOKIE_SECURE must be true when ENVIRONMENT=production")
        if self.cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        numbered = _NumberedGeminiKeys(settings_cls, env_settings, dotenv_settings)
        return init_settings, numbered, env_settings, dotenv_settings, file_secret_settings


class DatabaseSettings(BaseSettings):
    """The minimal slice needed by migrations, so they run without provider keys."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    database_url: str
    embedding_dim: int = Field(gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
