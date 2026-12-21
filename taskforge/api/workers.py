"""Read-only worker monitoring for the local development setup.

Only registered in trusted local mode (authentication explicitly disabled).
Global worker assignments are not safe to expose to project credentials.
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field as PydanticField

from taskforge.api.access import Sessions, require_local_caller
from taskforge.api.jobs import Page, PageQuery, ResponseModel, errors
from taskforge.jobs.workers import Health, ShutdownState, list_workers


class WorkerView(ResponseModel):
    id: UUID
    name: str
    shutdown_state: ShutdownState
    health: Health
    registered_at: datetime
    last_heartbeat_at: datetime
    heartbeat_age_seconds: float
    current_job_id: UUID | None = PydanticField(
        description="Recorded RUNNING assignment. May be an expired or abandoned lease."
    )
    current_job_lease_valid: bool | None = PydanticField(
        description="Whether that assignment's lease and deadline are still unexpired."
    )


class WorkerPage(Page[WorkerView]):
    evaluated_at: datetime
    offline_after_seconds: float


class WorkerQuery(PageQuery):
    shutdown_state: ShutdownState | None = None
    health: Health | None = None


router = APIRouter(
    prefix="/api/v1/workers",
    tags=["workers"],
    dependencies=[Depends(require_local_caller)],
    responses=errors(403, 414, 429, 503),
)


@router.get(
    "",
    response_model=WorkerPage,
    summary="List workers with heartbeat-derived health",
    description=(
        "`shutdown_state` is the persisted lifecycle. `health` is derived at "
        "`evaluated_at`: STOPPED if cleanly stopped, otherwise OFFLINE when the heartbeat "
        "is at least `offline_after_seconds` old, else ONLINE. OFFLINE is an observation: "
        "the worker may still hold an unexpired lease, and no job is recovered because of it."
    ),
    responses=errors(422),
)
def get_workers(
    request: Request, sessions: Sessions, query: Annotated[WorkerQuery, Query()]
) -> WorkerPage:
    offline_after = request.app.state.worker_offline_after
    with sessions() as session:
        listing = list_workers(session, offline_after_seconds=offline_after, **query.model_dump())
    return WorkerPage(
        items=[WorkerView.model_validate(w) for w in listing.workers],
        limit=query.limit,
        offset=query.offset,
        has_more=listing.has_more,
        evaluated_at=listing.evaluated_at,
        offline_after_seconds=offline_after,
    )
