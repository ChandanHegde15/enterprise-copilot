"""Consistent error responses (RFC 9457 ``application/problem+json``).

Internal error details are logged, never returned to the client.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_var

logger = logging.getLogger(__name__)

PROBLEM_JSON = "application/problem+json"


class AppError(Exception):
    """Base class for expected, client-facing errors."""

    status_code: int = 400
    title: str = "Bad request"
    type_: str = "about:blank"

    def __init__(self, detail: str | None = None, *, extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.extra = extra or {}


class UnauthorizedError(AppError):
    status_code = 401
    title = "Unauthorized"


class NotFoundError(AppError):
    status_code = 404
    title = "Not found"


class ConflictError(AppError):
    status_code = 409
    title = "Conflict"


class ForbiddenError(AppError):
    status_code = 403
    title = "Forbidden"


class PayloadTooLargeError(AppError):
    status_code = 413
    title = "Content too large"


class UnsupportedMediaTypeError(AppError):
    status_code = 415
    title = "Unsupported media type"


class UnprocessableError(AppError):
    status_code = 422
    title = "Unprocessable content"


class TooManyRequestsError(AppError):
    """A per-user rate limit; the response carries ``Retry-After`` (seconds)."""

    status_code = 429
    title = "Too many requests"

    def __init__(self, detail: str, *, retry_after_s: int, extra: dict[str, Any] | None = None):
        self.retry_after_s = max(1, int(retry_after_s))
        super().__init__(detail, extra={"retry_after_s": self.retry_after_s, **(extra or {})})


class ServiceUnavailableError(AppError):
    status_code = 503
    title = "Service unavailable"


def problem_response(
    status_code: int,
    *,
    title: str | None = None,
    detail: str | None = None,
    type_: str = "about:blank",
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": type_,
        "title": title or HTTPStatus(status_code).phrase,
        "status": status_code,
    }
    if detail:
        body["detail"] = detail
    request_id = request_id_var.get()
    if request_id:
        body["request_id"] = request_id
    if extra:
        body.update(extra)
    return JSONResponse(
        jsonable_encoder(body), status_code=status_code, media_type=PROBLEM_JSON, headers=headers
    )


async def _app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    headers = None
    if isinstance(exc, TooManyRequestsError):
        headers = {"Retry-After": str(exc.retry_after_s)}
    return problem_response(
        exc.status_code,
        title=exc.title,
        detail=exc.detail,
        type_=exc.type_,
        extra=exc.extra,
        headers=headers,
    )


async def _http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, str) else None
    return problem_response(exc.status_code, detail=detail, headers=exc.headers)


async def _validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return problem_response(
        422, title="Validation error", detail="Request is invalid.", extra={"errors": errors}
    )


async def _unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", exc_info=exc)
    return problem_response(500, detail="An unexpected error occurred.")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
