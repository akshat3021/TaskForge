"""Worker listing with health derived from heartbeat age.

A heartbeat is evidence of recent responsiveness, nothing more. Health is observation:
it never changes a job, a lease or a worker row.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy import DateTime, case, func, literal, select
from sqlalchemy.orm import Session

from taskforge.db.models import Job, JobStatus, Worker

Health = Literal["ONLINE", "OFFLINE", "STOPPED"]
ShutdownState = Literal["ACTIVE", "DRAINING", "STOPPED"]


@dataclass(frozen=True)
class WorkerRecord:
    id: uuid.UUID
    name: str
    shutdown_state: str
    health: Health
    registered_at: datetime
    last_heartbeat_at: datetime
    heartbeat_age_seconds: float
    current_job_id: uuid.UUID | None  # The recorded RUNNING assignment.
    current_job_lease_valid: bool | None  # Whether that assignment is still unexpired.


@dataclass(frozen=True)
class WorkerListing:
    workers: Sequence[WorkerRecord]
    has_more: bool
    evaluated_at: datetime


def list_workers(
    session: Session,
    *,
    offline_after_seconds: float,
    shutdown_state: ShutdownState | None,
    health: Health | None,
    limit: int,
    offset: int,
    at: datetime | None = None,
) -> WorkerListing:
    """One page of workers, all judged at a single database time.

    STOPPED is final whatever the heartbeat age; otherwise a heartbeat at least
    `offline_after_seconds` old means OFFLINE. `at` exists so tests can fix the clock.

    The session must be new. Its transaction is read-only REPEATABLE READ (this
    connection only; execution transactions are unaffected), so the evaluation time,
    the workers and their jobs all come from one snapshot, taken by the first statement.
    The time is read inside that snapshot, so no visible heartbeat can lie in its future.
    """
    session.connection(
        execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
    )
    evaluated_at = at or session.scalar(select(func.clock_timestamp()))
    age = literal(evaluated_at, DateTime(timezone=True)) - Worker.last_heartbeat_at
    health_expr = case(
        (Worker.shutdown_state == "STOPPED", "STOPPED"),
        (age >= timedelta(seconds=offline_after_seconds), "OFFLINE"),
        else_="ONLINE",
    )
    query = select(Worker, health_expr.label("health"))
    if shutdown_state is not None:
        query = query.where(Worker.shutdown_state == shutdown_state)
    if health is not None:
        query = query.where(health_expr == health)
    query = query.order_by(Worker.registered_at.desc(), Worker.id.desc())
    rows = session.execute(query.limit(limit + 1).offset(offset)).all()
    page = rows[:limit]

    # One query for the whole page. The RUNNING set is small: about one job per live worker.
    running = session.execute(
        select(Job.worker_id, Job.id, Job.lease_expires_at, Job.attempt_deadline_at).where(
            Job.status == JobStatus.RUNNING, Job.worker_id.in_([w.id for w, _ in page])
        )
    ).all()
    # A worker has one execution slot, but abandoned or unacknowledged claims stay RUNNING
    # until Phase 2C, so it can have several rows. Report one, deterministically: an
    # unexpired assignment if there is one, otherwise the one whose lease expired most
    # recently; ties go to the greater job ID.
    best: dict[uuid.UUID, tuple[tuple[bool, datetime, uuid.UUID], bool]] = {}
    for worker_id, job_id, lease_expires_at, deadline_at in running:
        valid = lease_expires_at > evaluated_at and deadline_at > evaluated_at
        rank = (valid, lease_expires_at, job_id)
        if worker_id not in best or rank > best[worker_id][0]:
            best[worker_id] = (rank, valid)
    current = {worker_id: (rank[2], valid) for worker_id, (rank, valid) in best.items()}

    return WorkerListing(
        workers=[
            WorkerRecord(
                id=worker.id,
                name=worker.name,
                shutdown_state=worker.shutdown_state,
                health=state,
                registered_at=worker.registered_at,
                last_heartbeat_at=worker.last_heartbeat_at,
                heartbeat_age_seconds=round(
                    (evaluated_at - worker.last_heartbeat_at).total_seconds(), 3
                ),
                current_job_id=current.get(worker.id, (None, None))[0],
                current_job_lease_valid=current.get(worker.id, (None, None))[1],
            )
            for worker, state in page
        ],
        has_more=len(rows) > limit,
        evaluated_at=evaluated_at,
    )
