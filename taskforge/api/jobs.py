"""Job endpoints for the fixed development project.

There is no authentication until Phase 3A, so these routes are registered only in
local and test environments and answer only loopback callers.
"""

import re
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from taskforge.db.dev_project import DEV_PROJECT_ID
from taskforge.db.models import JobStatus
from taskforge.jobs import queries
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.submission import (
    MAX_BODY_BYTES,
    SubmissionRequest,
    parse_submission,
    submit_job,
)

_LOOPBACK_CLIENTS = {"127.0.0.1", "::1"}
# Matched against the raw header: Starlette's parsed hostname falls back to the server
# address when the header is malformed, which would accept it.
_LOCAL_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?", re.IGNORECASE)
_IDEMPOTENCY_KEY = re.compile(r"[\x21-\x7e]{1,200}")  # Visible ASCII.
MAX_PAGE_SIZE = 100
MAX_OFFSET = 10_000


class ResponseModel(BaseModel):
    """Explicit allowlists: only declared attributes of a database row are exposed."""

    model_config = ConfigDict(from_attributes=True)


class SubmissionResponse(ResponseModel):
    id: UUID
    status: JobStatus
    task_type: str
    priority: int
    max_attempts: int
    available_at: datetime
    created_at: datetime
    idempotent_replay: bool = False


class JobSummary(ResponseModel):
    id: UUID
    task_type: str
    status: JobStatus
    priority: int
    attempt_count: int
    max_attempts: int
    available_at: datetime
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class JobDetail(JobSummary):
    payload: dict[str, Any]
    result: Any | None
    last_error: str | None


class Attempt(ResponseModel):
    id: UUID
    attempt_number: int
    worker_id: UUID
    started_at: datetime
    deadline_at: datetime
    finished_at: datetime | None
    outcome: str | None
    error: str | None
    duration_ms: int | None


class Event(ResponseModel):
    id: int
    event_type: str
    attempt_id: UUID | None
    created_at: datetime
    metadata: dict[str, Any] = Field(validation_alias="details")


class FieldError(BaseModel):
    field: str
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    fields: list[FieldError] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


_ERROR_TEXT = {
    400: "Malformed JSON",
    403: "Caller is not local",
    404: "Job not found",
    409: "Idempotency-Key reused for a different request",
    413: "Body or payload too large",
    415: "Content-Type is not application/json",
    422: "Validation failed",
    503: "Database unavailable, project missing or submission outcome unknown",
}


def errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {
        status: {"model": ErrorResponse, "description": _ERROR_TEXT[status]} for status in statuses
    }


class Page[Item](BaseModel):
    items: list[Item]
    limit: int
    offset: int
    has_more: bool


class PageQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limit: int = Field(default=20, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=MAX_OFFSET)


class JobQuery(PageQuery):
    status: JobStatus | None = None
    task_type: str | None = Field(default=None, pattern=r"^[a-z0-9_.]{1,100}$")
    priority: int | None = Field(default=None, ge=0, le=9)


def require_local_caller(request: Request) -> None:
    # The Host check stops DNS rebinding; the address check covers a non-loopback bind.
    client = request.client.host if request.client else None
    host = request.headers.get("host", "")
    if client not in _LOOPBACK_CLIENTS or not _LOCAL_HOST.fullmatch(host):
        raise RequestRejected(403, "local_access_only", "Only local callers are allowed")


def get_sessions(request: Request) -> sessionmaker[Session]:
    sessions = request.app.state.sessions
    if sessions is None:
        raise RequestRejected(503, "database_not_configured", "No database is configured")
    return sessions


Sessions = Annotated[sessionmaker[Session], Depends(get_sessions)]

router = APIRouter(
    prefix="/api/v1/jobs",
    tags=["jobs"],
    dependencies=[Depends(require_local_caller)],
    responses=errors(403, 503),
)


async def _read_body(request: Request) -> bytes:
    # A JSON content type forces browsers to preflight cross-origin requests, which fails.
    media_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type != "application/json":
        raise RequestRejected(
            415, "unsupported_media_type", "Content-Type must be application/json"
        )
    body = bytearray()
    async for chunk in request.stream():  # Bounded even without Content-Length.
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise RequestRejected(413, "body_too_large", "Request body exceeds 128 KiB")
    return bytes(body)


def _idempotency_key(request: Request) -> str | None:
    values = request.headers.getlist("idempotency-key")
    if not values:
        return None
    if len(values) > 1 or not _IDEMPOTENCY_KEY.fullmatch(values[0]):
        raise RequestRejected(
            422, "invalid_idempotency_key", "Idempotency-Key must be 1-200 visible ASCII characters"
        )
    return values[0]


@router.post(
    "",
    status_code=202,
    response_model=SubmissionResponse,
    responses={
        200: {"model": SubmissionResponse, "description": "Idempotent replay"},
        **errors(400, 409, 413, 415, 422),
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": SubmissionRequest.model_json_schema()}},
        },
        "parameters": [{"name": "Idempotency-Key", "in": "header", "schema": {"type": "string"}}],
    },
)
async def submit(request: Request, response: Response, sessions: Sessions) -> SubmissionResponse:
    body = await _read_body(request)
    key = _idempotency_key(request)
    submission = parse_submission(body, request.app.state.enabled_tasks)
    job, created = await run_in_threadpool(submit_job, sessions, DEV_PROJECT_ID, submission, key)
    if not created:
        response.status_code = 200
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    result = SubmissionResponse.model_validate(job)
    result.idempotent_replay = not created
    return result


@router.get("", response_model=Page[JobSummary], responses=errors(422))
def list_jobs(sessions: Sessions, query: Annotated[JobQuery, Query()]) -> Any:
    with sessions() as session:
        items, has_more = queries.list_jobs(session, DEV_PROJECT_ID, **query.model_dump())
    return _page(JobSummary, items, query, has_more)


@router.get("/{job_id}", response_model=JobDetail, responses=errors(404, 422))
def get_job(job_id: UUID, sessions: Sessions) -> Any:
    with sessions() as session:
        return JobDetail.model_validate(queries.get_job(session, DEV_PROJECT_ID, job_id))


@router.get("/{job_id}/attempts", response_model=Page[Attempt], responses=errors(404, 422))
def list_attempts(job_id: UUID, sessions: Sessions, query: Annotated[PageQuery, Query()]) -> Any:
    with sessions() as session:
        items, has_more = queries.list_attempts(
            session, DEV_PROJECT_ID, job_id, **query.model_dump()
        )
    return _page(Attempt, items, query, has_more)


@router.get("/{job_id}/events", response_model=Page[Event], responses=errors(404, 422))
def list_events(job_id: UUID, sessions: Sessions, query: Annotated[PageQuery, Query()]) -> Any:
    with sessions() as session:
        items, has_more = queries.list_events(session, DEV_PROJECT_ID, job_id, **query.model_dump())
    return _page(Event, items, query, has_more)


def _page[Item: ResponseModel](
    model: type[Item], rows: Any, query: PageQuery, has_more: bool
) -> Page[Item]:
    return Page[model](
        items=[model.model_validate(row) for row in rows],
        limit=query.limit,
        offset=query.offset,
        has_more=has_more,
    )
