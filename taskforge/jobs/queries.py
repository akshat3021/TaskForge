"""Read access to jobs. Every query is bounded and filtered by the owning project."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from taskforge.db.models import Job, JobAttempt, JobEvent
from taskforge.jobs.errors import RequestRejected


def _not_found() -> RequestRejected:
    # The same answer for "missing" and "belongs to another project".
    return RequestRejected(404, "job_not_found", "Job not found")


def _page[Row](
    session: Session, query: Select[tuple[Row]], limit: int, offset: int
) -> tuple[Sequence[Row], bool]:
    rows = session.scalars(query.limit(limit + 1).offset(offset)).all()
    return rows[:limit], len(rows) > limit


def list_jobs(
    session: Session,
    project_id: UUID,
    *,
    status: str | None,
    task_type: str | None,
    priority: int | None,
    limit: int,
    offset: int,
) -> tuple[Sequence[Job], bool]:
    query = select(Job).where(Job.project_id == project_id)
    if status is not None:
        query = query.where(Job.status == status)
    if task_type is not None:
        query = query.where(Job.task_type == task_type)
    if priority is not None:
        query = query.where(Job.priority == priority)
    return _page(session, query.order_by(Job.created_at.desc(), Job.id.desc()), limit, offset)


def get_job(session: Session, project_id: UUID, job_id: UUID) -> Job:
    job = session.scalars(
        select(Job).where(Job.project_id == project_id, Job.id == job_id)
    ).one_or_none()
    if job is None:
        raise _not_found()
    return job


def _require_job(session: Session, project_id: UUID, job_id: UUID) -> None:
    owned = select(Job.id).where(Job.project_id == project_id, Job.id == job_id)
    if session.scalar(owned) is None:
        raise _not_found()


def list_attempts(
    session: Session, project_id: UUID, job_id: UUID, *, limit: int, offset: int
) -> tuple[Sequence[JobAttempt], bool]:
    _require_job(session, project_id, job_id)
    query = select(JobAttempt).where(JobAttempt.job_id == job_id)
    return _page(session, query.order_by(JobAttempt.attempt_number), limit, offset)


def list_events(
    session: Session, project_id: UUID, job_id: UUID, *, limit: int, offset: int
) -> tuple[Sequence[JobEvent], bool]:
    _require_job(session, project_id, job_id)
    query = select(JobEvent).where(JobEvent.job_id == job_id)
    return _page(session, query.order_by(JobEvent.id), limit, offset)
