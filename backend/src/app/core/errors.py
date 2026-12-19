"""Typed application errors. Each carries a stable code the frontend can map to a message."""


class AppError(Exception):
    status_code = 500
    code = "INTERNAL_ERROR"
    message = "Something went wrong."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        self.message = message or self.message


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


class ProviderNotConfigured(AppError):
    status_code = 503
    code = "PROVIDER_NOT_CONFIGURED"
    message = "The selected provider is not configured."
