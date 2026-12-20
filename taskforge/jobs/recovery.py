"""Recover expired attempts without executing handlers or trusting worker health."""

import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from taskforge.db.models import Job, JobAttempt, JobEvent, JobStatus
from taskforge.jobs.retry import retry_delay_seconds

logger = logging.getLogger("taskforge.recovery")


def recover_expired_jobs(sessions: sessionmaker[Session], batch_size: int) -> int:
    """Examine at most one batch, committing each recovered attempt separately.

    Concurrent recoverers skip locked jobs. Even if a commit is not acknowledged,
    a subsequent pass sees the committed state or retries the still-expired row.
    """
    recovered = 0
    examined: set[uuid.UUID] = set()
    for _ in range(batch_size):
        with sessions.begin() as session:
            query = (
                select(Job)
                .where(
                    Job.status == JobStatus.RUNNING,
                    Job.lease_expires_at <= func.now(),
                )
                .order_by(Job.lease_expires_at, Job.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if examined:
                query = query.where(Job.id.not_in(examined))
            job = session.scalars(query).one_or_none()
            if job is None:
                break
            examined.add(job.id)
            attempt = session.scalars(
                select(JobAttempt)
                .where(JobAttempt.job_id == job.id, JobAttempt.finished_at.is_(None))
                .with_for_update()
            ).one_or_none()
            now = session.scalar(select(func.clock_timestamp()))
            if (
                attempt is None
                or attempt.worker_id != job.worker_id
                or attempt.attempt_number != job.attempt_count
                or attempt.deadline_at != job.attempt_deadline_at
            ):
                # Never invent history for an inconsistent row. Continue to other jobs.
                logger.error("expired job has inconsistent attempt", extra={"job_id": str(job.id)})
                continue
            if job.lease_expires_at is None or job.lease_expires_at > now:
                continue

            outcome = (
                "DEADLINE_EXCEEDED"
                if job.lease_expires_at == job.attempt_deadline_at
                else "LEASE_EXPIRED"
            )
            error = (
                "Attempt deadline exceeded" if outcome == "DEADLINE_EXCEEDED" else "Lease expired"
            )
            attempt.finished_at = now
            attempt.outcome = outcome
            attempt.error = error
            attempt.duration_ms = max(0, int((now - attempt.started_at).total_seconds() * 1000))
            details: dict[str, Any] = {"attempt": attempt.attempt_number, "reason": outcome.lower()}
            if job.attempt_count < job.max_attempts:
                delay = retry_delay_seconds(job.attempt_count)
                job.status = JobStatus.RETRY_WAIT
                job.available_at = now + timedelta(seconds=delay)
                event_type = "RETRY_SCHEDULED"
                details["delay_seconds"] = round(delay, 3)
            else:
                job.status = JobStatus.DEAD_LETTER
                job.completed_at = now
                event_type = "DEAD_LETTERED"

            job.worker_id = job.lease_token = None
            job.lease_expires_at = job.attempt_deadline_at = None
            job.last_error = error
            job.result = None
            job.updated_at = now
            session.add(
                JobEvent(
                    job_id=job.id, attempt_id=attempt.id, event_type=event_type, details=details
                )
            )
        recovered += 1
    return recovered
