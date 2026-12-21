"""Project-scoped job API; transport and identity are checked separately."""

import asyncio
import re
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from taskforge.api.access import ProjectId, Sessions, require_local_caller
from taskforge.db.models import JobStatus
from taskforge.jobs import queries
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.submission import (
    MAX_BODY_BYTES,
    SubmissionRequest,
    parse_submission,
    submit_job,
)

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
    400: "Malformed JSON or invalid request framing",
    408: "Request body deadline exceeded",
    414: "Query string too large",
    401: "Missing or invalid API key",
    403: "Caller is not local or credentials are disabled",
    404: "Job not found",
    409: "Idempotency-Key reused for a different request",
    413: "Body or payload too large",
    415: "Content-Type is not application/json",
    422: "Validation failed",
    429: "Local or project rate or active-job limit reached",
    503: "API busy, database unavailable, project missing or submission outcome unknown",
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


router = APIRouter(
    prefix="/api/v1/jobs",
    tags=["jobs"],
    dependencies=[Depends(require_local_caller)],
    responses=errors(401, 403, 414, 429, 503),
)


async def _read_body(request: Request) -> bytes:
    # Reject ambiguous metadata; actual framing remains the HTTP server's responsibility.
    content_types = request.headers.getlist("content-type")
    media_type = content_types[0].split(";")[0].strip().lower() if content_types else ""
    encodings = request.headers.getlist("content-encoding")
    if (
        len(content_types) != 1
        or media_type != "application/json"
        or (encodings and encodings != ["identity"])
    ):
        raise RequestRejected(
            415, "unsupported_media_type", "An uncompressed application/json body is required"
        )
    lengths = request.headers.getlist("content-length")
    if lengths:
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,20}", lengths[0]):
            raise RequestRejected(400, "invalid_content_length", "Invalid Content-Length")
        if int(lengths[0]) > MAX_BODY_BYTES:
            raise RequestRejected(413, "body_too_large", "Request body exceeds 128 KiB")
    body = bytearray()
    try:
        async with asyncio.timeout(request.app.state.api_body_timeout_seconds):
            async for chunk in request.stream():
                # Check before copying a potentially oversized ASGI chunk.
                if len(chunk) > MAX_BODY_BYTES - len(body):
                    raise RequestRejected(413, "body_too_large", "Request body exceeds 128 KiB")
                body += chunk
    except TimeoutError:
        raise RequestRejected(408, "body_timeout", "Request body deadline exceeded") from None
    except ClientDisconnect:
        raise RequestRejected(400, "client_disconnected", "Request body was interrupted") from None
    if lengths and len(body) != int(lengths[0]):
        raise RequestRejected(400, "invalid_content_length", "Invalid Content-Length")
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
        **errors(400, 408, 409, 413, 415, 422),
    },
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": SubmissionRequest.model_json_schema()}},
        },
        "parameters": [{"name": "Idempotency-Key", "in": "header", "schema": {"type": "string"}}],
    },
)
async def submit(
    request: Request, response: Response, project_id: ProjectId, sessions: Sessions
) -> SubmissionResponse:
    body = await _read_body(request)
    key = _idempotency_key(request)
    submission = parse_submission(body, request.app.state.enabled_tasks)
    job, created = await run_in_threadpool(
        submit_job, sessions, project_id, submission, key, request.app.state.api_max_active_jobs
    )
    if not created:
        response.status_code = 200
    response.headers["Location"] = f"/api/v1/jobs/{job.id}"
    result = SubmissionResponse.model_validate(job)
    result.idempotent_replay = not created
    return result


@router.get("", response_model=Page[JobSummary], responses=errors(422))
def list_jobs(
    project_id: ProjectId, sessions: Sessions, query: Annotated[JobQuery, Query()]
) -> Any:
    with sessions() as session:
        items, has_more = queries.list_jobs(session, project_id, **query.model_dump())
    return _page(JobSummary, items, query, has_more)


@router.get("/{job_id}", response_model=JobDetail, responses=errors(404, 422))
def get_job(job_id: UUID, project_id: ProjectId, sessions: Sessions) -> Any:
    with sessions() as session:
        return JobDetail.model_validate(queries.get_job(session, project_id, job_id))


@router.get("/{job_id}/attempts", response_model=Page[Attempt], responses=errors(404, 422))
def list_attempts(
    job_id: UUID, project_id: ProjectId, sessions: Sessions, query: Annotated[PageQuery, Query()]
) -> Any:
    with sessions() as session:
        items, has_more = queries.list_attempts(session, project_id, job_id, **query.model_dump())
    return _page(Attempt, items, query, has_more)


@router.get("/{job_id}/events", response_model=Page[Event], responses=errors(404, 422))
def list_events(
    job_id: UUID, project_id: ProjectId, sessions: Sessions, query: Annotated[PageQuery, Query()]
) -> Any:
    with sessions() as session:
        items, has_more = queries.list_events(session, project_id, job_id, **query.model_dump())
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
