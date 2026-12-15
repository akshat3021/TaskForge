"""One error shape, `{"error": {"code", "message", "fields"?}}`, with nothing sensitive.

Database exception text can quote row values, so it is never logged or returned.
Only the exception class, SQLSTATE and constraint name are recorded.
"""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError, TimeoutError
from starlette.exceptions import HTTPException

from taskforge.jobs.errors import RequestRejected

logger = logging.getLogger(__name__)


def error_response(
    status_code: int,
    code: str,
    message: str,
    fields: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    error: dict[str, object] = {"code": code, "message": message}
    if fields:
        error["fields"] = fields
    return JSONResponse({"error": error}, status_code=status_code, headers=headers)


def _rejected(request: Request, error: RequestRejected) -> JSONResponse:
    return error_response(error.status_code, error.code, error.message, error.fields)


def _invalid_parameters(request: Request, error: RequestValidationError) -> JSONResponse:
    fields = [
        {"field": ".".join(str(part) for part in item["loc"])[:100], "message": item["msg"]}
        for item in error.errors()[:10]
    ]
    return error_response(422, "invalid_request", "Request validation failed", fields)


def _http_error(request: Request, error: HTTPException) -> JSONResponse:
    code = {404: "not_found", 405: "method_not_allowed"}.get(error.status_code, "http_error")
    return error_response(error.status_code, code, str(error.detail), headers=error.headers)


def _database_error(request: Request, error: SQLAlchemyError) -> JSONResponse:
    original = getattr(error, "orig", None)
    diagnostic = getattr(original, "diag", None)
    logger.error(
        "database error",
        extra={
            "error_class": type(error).__name__,
            "sqlstate": getattr(original, "sqlstate", None),
            "constraint": getattr(diagnostic, "constraint_name", None),
        },
    )
    if isinstance(error, OperationalError | InterfaceError | TimeoutError):
        return error_response(
            503,
            "database_unavailable",
            "The database is unavailable; try again later",
            headers={"Retry-After": "2"},
        )
    return error_response(500, "internal_error", "The request could not be completed")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RequestRejected, _rejected)
    app.add_exception_handler(RequestValidationError, _invalid_parameters)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(SQLAlchemyError, _database_error)
