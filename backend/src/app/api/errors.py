"""Uniform JSON error bodies: {"error": {"code", "message", "request_id"}}."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppError, RateLimited, RetryLater
from app.core.request_context import current_request_id

logger = logging.getLogger("app.errors")


def error_response(
    status_code: int, code: str, message: str, *, extra: dict[str, object] | None = None
) -> JSONResponse:
    error: dict[str, object] = {
        "code": code,
        "message": message,
        "request_id": current_request_id(),
    }
    error.update(extra or {})
    return JSONResponse(status_code=status_code, content={"error": error})


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RateLimited)
    async def _rate_limited(_: Request, exc: RateLimited) -> JSONResponse:
        response = error_response(
            exc.status_code,
            exc.code,
            exc.message,
            extra={"retry_after_seconds": exc.retry_after_seconds, "limit": exc.limit},
        )
        response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(RetryLater)
    async def _retry_later(_: Request, exc: RetryLater) -> JSONResponse:
        response = error_response(
            exc.status_code,
            exc.code,
            exc.message,
            extra={"retry_after_seconds": exc.retry_after_seconds},
        )
        response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        if exc.status_code >= 500:
            # The client sees only the code and the request id; this line, keyed by the same
            # request id, says what went wrong.
            logger.warning(
                "request_failed",
                extra={"ctx": {"code": exc.code, "reason": exc.reason or exc.message}},
            )
        return error_response(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return error_response(422, "VALIDATION_ERROR", "Request validation failed.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return error_response(exc.status_code, code, str(exc.detail))
