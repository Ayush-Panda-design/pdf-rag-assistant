"""Typed application errors. Each carries a stable code the frontend can map to a message."""


class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    message = "Something went wrong."

    def __init__(self, message: str | None = None, *, reason: str | None = None) -> None:
        super().__init__(message or self.message)
        self.message = message or self.message
        # What actually went wrong, for the logs only: the client sees `code` and `message`.
        # It must never hold secrets or document text.
        self.reason = reason


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"
    message = "Resource not found."


class ValidationFailed(AppError):
    status_code = 422
    code = "VALIDATION_ERROR"
    message = "Request validation failed."


class DatabaseUnavailable(AppError):
    status_code = 503
    code = "DB_UNAVAILABLE"
    message = "The database is unavailable."


class InvalidPdf(AppError):
    status_code = 422
    code = "INVALID_PDF"
    message = "The file is not a valid PDF."


class FileTooLarge(AppError):
    status_code = 413
    code = "FILE_TOO_LARGE"
    message = "The file exceeds the upload size limit."


class TooManyPages(AppError):
    status_code = 422
    code = "TOO_MANY_PAGES"
    message = "The PDF has more pages than allowed."


class EncryptedPdf(AppError):
    status_code = 422
    code = "ENCRYPTED_PDF"
    message = "Encrypted or password-protected PDFs are not supported."


class NoExtractableText(AppError):
    status_code = 422
    code = "NO_EXTRACTABLE_TEXT"
    message = "No text could be extracted. Scanned PDFs are not supported (no OCR)."


class EmbeddingMismatch(AppError):
    status_code = 409
    code = "EMBEDDING_MISMATCH"
    message = "The document was embedded with a different model or dimension."


class DocumentNotReady(AppError):
    status_code = 409
    code = "DOCUMENT_NOT_READY"
    message = "The document is still being processed or failed to process."


class StorageUnavailable(AppError):
    """The file store refused or did not answer. `reason` is the provider's error code or the
    kind of network failure, never a message that could carry credentials or a signature."""

    status_code = 503
    code = "STORAGE_UNAVAILABLE"
    message = "File storage is not responding. Please try again in a minute."

    reason: str

    def __init__(self, *, operation: str, reason: str) -> None:
        super().__init__(reason=reason)
        self.operation = operation

    def __str__(self) -> str:
        return f"{self.message} ({self.operation}: {self.reason})"


class StoredFileMissing(AppError):
    status_code = 422
    code = "STORED_FILE_MISSING"
    message = "The uploaded file is no longer stored. Delete this document and upload it again."


class ProviderBusy(AppError):
    status_code = 503
    code = "LLM_BUSY"
    message = "The assistant is busy right now. Please try again in a moment."

    def __init__(
        self,
        message: str | None = None,
        *,
        reason: str | None = None,
        retry_after: float | None = None,
        project_quota: bool = False,
    ) -> None:
        super().__init__(message, reason=reason)
        self.retry_after = retry_after  # seconds the provider asked to wait, if it said
        # The provider named a quota of the calling project, so another project is not affected.
        # False for anything else, such as a provider that is overloaded for everyone.
        self.project_quota = project_quota


class ProviderUnavailable(ProviderBusy):
    """The circuit breaker is open: recent calls kept failing, so new ones fail fast for a while
    instead of each waiting for its own timeout. Shown like ProviderBusy."""

    message = "The assistant is not available right now. Please try again in a minute."


class ProviderQuotaExhausted(AppError):
    """A usage cap that retrying will not fix (for example a free tier's daily request limit)."""

    status_code = 503
    code = "LLM_QUOTA_EXHAUSTED"
    message = "The assistant is not available right now. Please try again later."

    def __init__(
        self,
        message: str | None = None,
        *,
        reason: str | None = None,
        project_quota: bool = False,
    ) -> None:
        super().__init__(message, reason=reason)
        self.project_quota = project_quota


class ProviderTimeout(AppError):
    status_code = 504
    code = "LLM_TIMEOUT"
    message = "That took too long. Please try again."


class ProviderError(AppError):
    status_code = 502
    code = "PROVIDER_ERROR"
    message = "The assistant could not finish this. Please try again."


class ProviderNotConfigured(AppError):
    status_code = 503
    code = "PROVIDER_NOT_CONFIGURED"
    message = "The assistant is not available right now. Please try again later."


class AuthenticationRequired(AppError):
    status_code = 401
    code = "UNAUTHENTICATED"
    message = "Please sign in to continue."


class InvalidCredentials(AppError):
    status_code = 401
    code = "INVALID_CREDENTIALS"
    message = "Incorrect email or password."


class GoogleAuthFailed(AppError):
    status_code = 401
    code = "GOOGLE_AUTH_FAILED"
    message = "Google sign-in failed. Please try again."


class GoogleNotConfigured(AppError):
    status_code = 503
    code = "GOOGLE_NOT_CONFIGURED"
    message = "Sign-in with Google is not set up."


class EmailTaken(AppError):
    status_code = 409
    code = "EMAIL_TAKEN"
    message = "An account with this email already exists."


class WeakPassword(AppError):
    status_code = 422
    code = "WEAK_PASSWORD"
    message = "Choose a stronger password."


class Forbidden(AppError):
    status_code = 403
    code = "FORBIDDEN"
    message = "This request is not allowed."


class RateLimited(AppError):
    """The user did something too often. `retry_after_seconds` says when to try again."""

    status_code = 429
    code = "RATE_LIMITED"
    message = "You are doing that too often. Please try again later."

    def __init__(
        self, message: str | None = None, *, retry_after_seconds: int = 60, limit: str = ""
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)
        self.limit = limit


class LimitReached(AppError):
    """A fixed allowance is used up (for example the number of documents). Waiting won't help."""

    status_code = 403
    code = "LIMIT_REACHED"
    message = "You have reached the limit for your account."


class RetryLater(AppError):
    """An error the client should retry after a known wait (sent as Retry-After)."""

    def __init__(self, message: str | None = None, *, retry_after_seconds: int = 2) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, retry_after_seconds)


class RequestInProgress(RetryLater):
    """A repeat of a request (same Idempotency-Key) that is still running."""

    status_code = 409
    code = "REQUEST_IN_PROGRESS"
    message = "This request is still being processed. Please wait a moment."


class QueueFull(RetryLater):
    """Too many documents are waiting to be processed; nothing was stored."""

    status_code = 503
    code = "QUEUE_FULL"
    message = "Many documents are waiting to be processed. Please upload this one again later."


class IdempotencyKeyReused(AppError):
    """An Idempotency-Key sent again with a different request body."""

    status_code = 422
    code = "IDEMPOTENCY_KEY_REUSED"
    message = "This request key was already used for a different request."


class DocumentNeedsReprocessing(AppError):
    status_code = 409
    code = "DOCUMENT_NEEDS_REPROCESSING"
    message = (
        "This PDF was read before drafting was available, so its page text was not kept. "
        "Ask the administrator to run `python -m app.cli documents reprocess`, or delete the "
        "PDF and upload it again."
    )


class DraftChanged(AppError):
    status_code = 409
    code = "DRAFT_CHANGED"
    message = "This draft was changed in another window. Reload it to see the latest version."


class DetailRefused(AppError):
    """A detail typed on a draft that cannot be right, such as a date that is none."""

    status_code = 422
    code = "DETAIL_REFUSED"
    message = "This detail can't be saved like that."


class ParagraphRefused(AppError):
    status_code = 422
    code = "PARAGRAPH_REFUSED"
    message = "This paragraph can't be changed like that."


class LetterChanged(AppError):
    status_code = 409
    code = "LETTER_CHANGED"
    message = (
        "This letter was changed in another window. Copy what you typed, then reload the page to "
        "see the latest version."
    )


class DraftHasIssues(AppError):
    status_code = 409
    code = "DRAFT_HAS_ISSUES"
    message = "Fix the points marked on the draft before downloading it."
