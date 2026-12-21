"""Local-only read-only monitoring, with a separate opt-in operator credential."""

import hashlib
import hmac
import re
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from taskforge.api.access import Sessions, require_local_caller
from taskforge.api.jobs import JobSummary, Page, PageQuery, ResponseModel, errors
from taskforge.api.workers import WorkerPage, WorkerQuery, get_workers
from taskforge.db.models import Job, JobAttempt, JobStatus
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.monitoring import overview, read_snapshot

_bearer = HTTPBearer(auto_error=False, scheme_name="TaskForgeOperator")


def require_operator(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
) -> None:
    digest = request.app.state.operator_digest
    if (
        digest is not None
        and len(request.headers.getlist("authorization")) == 1
        and credentials is not None
        and credentials.scheme.lower() == "bearer"
        and re.fullmatch(r"tfo_[0-9a-f]{64}", credentials.credentials)
        and hmac.compare_digest(digest, hashlib.sha256(credentials.credentials.encode()).digest())
    ):
        response.headers["Cache-Control"] = "no-store"
        return
    raise RequestRejected(401, "invalid_operator_token", "A valid operator token is required")


class JobCounts(ResponseModel):
    queued: int
    running: int
    retry_wait: int
    succeeded: int
    dead_letter: int
    due: int
    scheduled: int
    expired_running: int
    succeeded_24h: int
    dead_letter_24h: int


class WorkerCounts(ResponseModel):
    online: int
    offline: int
    stopped: int


class AttemptCounts(ResponseModel):
    finished_24h: int
    succeeded_24h: int
    retryable_24h: int
    mean_success_duration_ms_24h: float | None


class Overview(ResponseModel):
    evaluated_at: datetime
    window_started_at: datetime
    jobs: JobCounts
    workers: WorkerCounts
    attempts: AttemptCounts
    mean_submission_to_first_claim_ms_24h: float | None


class OperatorJob(JobSummary):
    project_id: UUID


class OperatorJobQuery(PageQuery):
    project_id: UUID | None = None
    status: JobStatus | None = None


class OperatorAttempt(ResponseModel):
    id: UUID
    attempt_number: int
    worker_id: UUID
    started_at: datetime
    deadline_at: datetime
    finished_at: datetime | None
    outcome: str | None
    duration_ms: int | None


router = APIRouter(
    prefix="/api/v1/monitoring",
    tags=["monitoring"],
    dependencies=[Depends(require_local_caller), Depends(require_operator)],
    responses=errors(401, 403, 414, 429, 503),
)


@router.get("/overview", response_model=Overview)
def get_overview(request: Request, sessions: Sessions) -> Overview:
    with sessions() as session:
        return Overview.model_validate(overview(session, request.app.state.worker_offline_after))


@router.get("/workers", response_model=WorkerPage, responses=errors(422))
def monitor_workers(
    request: Request, sessions: Sessions, query: Annotated[WorkerQuery, Query()]
) -> WorkerPage:
    return get_workers(request, sessions, query)


@router.get("/jobs", response_model=Page[OperatorJob], responses=errors(422))
def monitor_jobs(
    sessions: Sessions, query: Annotated[OperatorJobQuery, Query()]
) -> Page[OperatorJob]:
    # Select only the public metadata fields. Never fetch payloads or error strings.
    statement = select(*(getattr(Job, name) for name in OperatorJob.model_fields))
    if query.project_id is not None:
        statement = statement.where(Job.project_id == query.project_id)
    if query.status is not None:
        statement = statement.where(Job.status == query.status)
    statement = statement.order_by(Job.created_at.desc(), Job.id.desc())
    with sessions() as session:
        read_snapshot(session)
        rows = (
            session.execute(statement.limit(query.limit + 1).offset(query.offset)).mappings().all()
        )
        return Page[OperatorJob](
            items=[OperatorJob.model_validate(row) for row in rows[: query.limit]],
            limit=query.limit,
            offset=query.offset,
            has_more=len(rows) > query.limit,
        )


@router.get(
    "/jobs/{job_id}/attempts", response_model=Page[OperatorAttempt], responses=errors(404, 422)
)
def monitor_attempts(
    job_id: UUID, sessions: Sessions, query: Annotated[PageQuery, Query()]
) -> Page[OperatorAttempt]:
    with sessions() as session:
        read_snapshot(session)
        if session.scalar(select(Job.id).where(Job.id == job_id)) is None:
            raise RequestRejected(404, "not_found", "Job not found")
        statement = (
            select(*(getattr(JobAttempt, name) for name in OperatorAttempt.model_fields))
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number)
            .limit(query.limit + 1)
            .offset(query.offset)
        )
        rows = session.execute(statement).mappings().all()
        return Page[OperatorAttempt](
            items=[OperatorAttempt.model_validate(row) for row in rows[: query.limit]],
            limit=query.limit,
            offset=query.offset,
            has_more=len(rows) > query.limit,
        )
