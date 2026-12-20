"""Worker-side database operations: register, claim, renew a lease, finish an attempt.

Each function is one explicit transaction. Row locks are held only for the duration
of the call, never while a handler runs. Time-sensitive checks happen in a statement
issued *after* the row lock is acquired, so a wait for the lock cannot leave a stale
verdict.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.db.models import Job, JobAttempt, JobEvent, JobStatus, Worker
from taskforge.jobs.errors import contains_nul
from taskforge.jobs.registry import TASKS
from taskforge.jobs.retry import retry_delay_seconds

MAX_RESULT_BYTES = 64 * 1024
MAX_ERROR_CHARS = 1000


class ClaimOutcomeUnknown(Exception):
    """The claim's commit was not acknowledged; the job may or may not be RUNNING."""


class FinalizationOutcomeUnknown(Exception):
    """The finalizing commit was not acknowledged."""


class InvalidResult(Exception):
    """A handler returned something that cannot be stored."""


@dataclass(frozen=True)
class ClaimedAttempt:
    """Everything the worker needs after the claim commits. Holds no session."""

    job_id: uuid.UUID
    attempt_id: uuid.UUID
    task_type: str
    payload: dict[str, Any]
    attempt_number: int
    max_attempts: int
    worker_id: uuid.UUID
    lease_token: uuid.UUID
    lease_expires_at: datetime
    deadline_at: datetime


@dataclass(frozen=True)
class Outcome:
    kind: Literal["succeeded", "retryable_error", "permanent_error"]
    result: dict[str, Any] | None = None
    error: str | None = None


def validated_result(value: object) -> dict[str, Any]:
    """Return the JSON-normalized result, or raise InvalidResult."""
    if not isinstance(value, dict):
        raise InvalidResult("result is not an object")
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError):
        raise InvalidResult("result is not finite JSON") from None
    normalized = json.loads(encoded)
    if len(encoded.encode()) > MAX_RESULT_BYTES or contains_nul(normalized):
        raise InvalidResult("result is too large or unstorable")
    return normalized


def register_worker(sessions: sessionmaker[Session], worker_id: uuid.UUID, name: str) -> None:
    # Idempotent for the same process: a retry after an unacknowledged commit is safe.
    statement = insert(Worker).values(id=worker_id, name=name).on_conflict_do_nothing()
    with sessions.begin() as session:
        session.execute(statement)


def set_worker_state(
    sessions: sessionmaker[Session], worker_id: uuid.UUID, state: Literal["DRAINING", "STOPPED"]
) -> None:
    statement = update(Worker).where(Worker.id == worker_id).values(shutdown_state=state)
    if state == "DRAINING":
        statement = statement.where(Worker.shutdown_state == "ACTIVE")
    with sessions.begin() as session:
        session.execute(statement.values(last_heartbeat_at=func.clock_timestamp()))


def record_heartbeat(sessions: sessionmaker[Session], worker_id: uuid.UUID) -> bool:
    """Stamp the worker's heartbeat with database time.

    A STOPPED worker is never touched, so a late heartbeat cannot revive it or move
    its timestamp. Returns False in that case.
    """
    statement = (
        update(Worker)
        .where(Worker.id == worker_id, Worker.shutdown_state != "STOPPED")
        .values(last_heartbeat_at=func.clock_timestamp())
        .returning(Worker.id)
        .execution_options(synchronize_session=False)
    )
    with sessions.begin() as session:
        return session.execute(statement).scalar_one_or_none() is not None


def claim_next_job(
    sessions: sessionmaker[Session],
    worker_id: uuid.UUID,
    task_types: frozenset[str],
    lease_seconds: int,
) -> ClaimedAttempt | None:
    """Atomically claim the best eligible job this worker can run, or return None.

    The row lock comes from the SELECT itself, so there is no check-then-update gap.
    SKIP LOCKED passes over rows other workers are claiming. Priority order is
    best-effort under concurrency. Jobs of types this worker does not run stay put.
    """
    query = (
        select(Job)
        .where(
            Job.status.in_([JobStatus.QUEUED, JobStatus.RETRY_WAIT]),
            Job.available_at <= func.now(),
            Job.attempt_count < Job.max_attempts,
            Job.task_type.in_(sorted(task_types)),
        )
        .order_by(Job.priority.desc(), Job.available_at, Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    with sessions() as session:  # Closing without a commit rolls back.
        job = session.scalars(query).one_or_none()
        if job is None:
            return None
        now = session.scalar(select(func.clock_timestamp()))  # One time for every field.
        runtime = TASKS[job.task_type].max_runtime_seconds
        attempt = JobAttempt(
            id=uuid.uuid4(),
            job_id=job.id,
            worker_id=worker_id,
            attempt_number=job.attempt_count + 1,
            started_at=now,
            deadline_at=now + timedelta(seconds=runtime),
        )
        job.status = JobStatus.RUNNING
        job.attempt_count = attempt.attempt_number
        job.worker_id = worker_id
        job.lease_token = uuid.uuid4()
        job.lease_expires_at = now + timedelta(seconds=min(lease_seconds, runtime))
        job.attempt_deadline_at = attempt.deadline_at
        job.updated_at = now
        session.add(attempt)
        session.flush()  # The event references the attempt.
        session.add(
            JobEvent(
                job_id=job.id,
                attempt_id=attempt.id,
                event_type="CLAIMED",
                details={"attempt": attempt.attempt_number, "worker_id": str(worker_id)},
            )
        )
        claimed = ClaimedAttempt(
            job_id=job.id,
            attempt_id=attempt.id,
            task_type=job.task_type,
            payload=job.payload,
            attempt_number=attempt.attempt_number,
            max_attempts=job.max_attempts,
            worker_id=worker_id,
            lease_token=job.lease_token,
            lease_expires_at=job.lease_expires_at,
            deadline_at=attempt.deadline_at,
        )
        session.flush()  # A constraint failure here is definite; only COMMIT can be unknown.
        try:
            session.commit()
        except SQLAlchemyError:
            raise ClaimOutcomeUnknown from None
        return claimed


def owns_attempt(job: Job, claim: ClaimedAttempt, now: datetime) -> bool:
    """Whether `claim` still owns the job, judged at database time `now`."""
    return (
        job.status == JobStatus.RUNNING
        and job.worker_id == claim.worker_id
        and job.lease_token == claim.lease_token
        and job.lease_expires_at is not None
        and job.lease_expires_at > now
        and job.attempt_deadline_at is not None
        and job.attempt_deadline_at > now
    )


def renew_lease(sessions: sessionmaker[Session], claim: ClaimedAttempt, lease_seconds: int) -> bool:
    """Extend the lease, never past the fixed deadline. False means ownership is lost."""
    with sessions() as session:
        # 1. Lock first (may wait). 2. Judge time in later statements.
        session.execute(select(Job.id).where(Job.id == claim.job_id).with_for_update()).one()
        renewed = session.execute(
            update(Job)
            .where(
                Job.id == claim.job_id,
                Job.status == JobStatus.RUNNING,
                Job.worker_id == claim.worker_id,
                Job.lease_token == claim.lease_token,
                Job.lease_expires_at > func.clock_timestamp(),
                Job.attempt_deadline_at > func.clock_timestamp(),
            )
            .values(
                lease_expires_at=func.least(
                    func.clock_timestamp() + timedelta(seconds=lease_seconds),
                    Job.attempt_deadline_at,
                ),
                updated_at=func.clock_timestamp(),
            )
            .returning(Job.id)
            .execution_options(synchronize_session=False)
        ).scalar_one_or_none()
        if renewed is None:
            return False
        session.commit()  # Heartbeats are separate: a heartbeat problem cannot fail a renewal.
        return True


def ownership_state(sessions: sessionmaker[Session], claim: ClaimedAttempt) -> str:
    """Why `claim` no longer owns its job. For diagnostics only; not an authority."""
    query = select(
        Job.status,
        Job.worker_id,
        Job.lease_token,
        Job.lease_expires_at,
        Job.attempt_deadline_at,
        func.clock_timestamp(),
    ).where(Job.id == claim.job_id)
    try:
        with sessions() as session:
            row = session.execute(query).one_or_none()
    except SQLAlchemyError:
        return "unknown"
    if row is None:
        return "job_missing"
    status, worker_id, token, lease_expires_at, deadline_at, now = row
    if status != JobStatus.RUNNING:
        return "job_finished"  # For example the outcome was just recorded.
    if (worker_id, token) != (claim.worker_id, claim.lease_token):
        return "owner_changed"
    if deadline_at is not None and deadline_at <= now:
        return "deadline_expired"
    if lease_expires_at is not None and lease_expires_at <= now:
        return "lease_expired"
    return "unknown"


def finish_attempt(
    sessions: sessionmaker[Session], claim: ClaimedAttempt, outcome: Outcome
) -> bool:
    """Record the outcome if, and only if, `claim` still owns the job.

    Updates the job, closes the attempt and writes the event in one transaction.
    Returns False, having changed nothing, when ownership is lost.
    """
    with sessions() as session:
        # Lock order is always job, then attempt. Either lock may have to wait, so the
        # clock is read only once both are held: ownership can end during either wait.
        job = session.scalars(select(Job).where(Job.id == claim.job_id).with_for_update()).one()
        attempt = session.scalars(
            select(JobAttempt)
            .where(
                JobAttempt.id == claim.attempt_id,
                JobAttempt.job_id == claim.job_id,
                JobAttempt.worker_id == claim.worker_id,
                JobAttempt.attempt_number == claim.attempt_number,
                JobAttempt.finished_at.is_(None),
            )
            .with_for_update()
        ).one_or_none()
        now = session.scalar(select(func.clock_timestamp()))
        if attempt is None or not owns_attempt(job, claim, now):
            return False

        error = outcome.error[:MAX_ERROR_CHARS] if outcome.error else None
        details: dict[str, Any] = {"attempt": claim.attempt_number}
        if outcome.kind == "succeeded":
            job.status, job.result, job.last_error = JobStatus.SUCCEEDED, outcome.result, None
            job.completed_at = now
            attempt.outcome, event_type = "SUCCEEDED", "SUCCEEDED"
        else:
            job.last_error = error
            attempt.outcome = (
                "PERMANENT_ERROR" if outcome.kind == "permanent_error" else "RETRYABLE_ERROR"
            )
            if outcome.kind == "retryable_error" and claim.attempt_number < job.max_attempts:
                delay = retry_delay_seconds(claim.attempt_number)
                job.status, job.available_at = JobStatus.RETRY_WAIT, now + timedelta(seconds=delay)
                event_type, details["delay_seconds"] = "RETRY_SCHEDULED", round(delay, 3)
            else:
                job.status, job.completed_at = JobStatus.DEAD_LETTER, now
                event_type = "DEAD_LETTERED"
                details["reason"] = (
                    "permanent_error" if outcome.kind == "permanent_error" else "retries_exhausted"
                )
        job.worker_id = job.lease_token = None
        job.lease_expires_at = job.attempt_deadline_at = None
        job.updated_at = now
        attempt.finished_at, attempt.error = now, error
        attempt.duration_ms = max(0, int((now - attempt.started_at).total_seconds() * 1000))
        session.flush()
        session.add(
            JobEvent(job_id=job.id, attempt_id=attempt.id, event_type=event_type, details=details)
        )
        session.flush()
        try:
            session.commit()
        except SQLAlchemyError:
            raise FinalizationOutcomeUnknown from None
        return True
