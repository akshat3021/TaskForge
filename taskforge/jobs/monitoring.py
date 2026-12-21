"""Read-only operational snapshots. No scheduler, worker or project state is mutated."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taskforge.db.models import Job, JobAttempt, Worker


def read_snapshot(session: Session) -> datetime:
    """Start a new session's single read-only snapshot and sample database time."""
    session.connection(
        execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
    )
    return session.execute(select(func.clock_timestamp())).scalar_one()


def overview(session: Session, offline_after_seconds: float) -> dict:
    now = read_snapshot(session)
    since = now - timedelta(hours=24)
    waiting = Job.status.in_(("QUEUED", "RETRY_WAIT"))
    counts = (
        session.execute(
            select(
                func.count().filter(Job.status == "QUEUED").label("queued"),
                func.count().filter(Job.status == "RUNNING").label("running"),
                func.count().filter(Job.status == "RETRY_WAIT").label("retry_wait"),
                func.count().filter(Job.status == "SUCCEEDED").label("succeeded"),
                func.count().filter(Job.status == "DEAD_LETTER").label("dead_letter"),
                func.count().filter(waiting, Job.available_at <= now).label("due"),
                func.count().filter(waiting, Job.available_at > now).label("scheduled"),
                func.count()
                .filter(
                    Job.status == "RUNNING",
                    (Job.lease_expires_at <= now) | (Job.attempt_deadline_at <= now),
                )
                .label("expired_running"),
                func.count()
                .filter(
                    Job.status == "SUCCEEDED", Job.completed_at >= since, Job.completed_at <= now
                )
                .label("succeeded_24h"),
                func.count()
                .filter(
                    Job.status == "DEAD_LETTER", Job.completed_at >= since, Job.completed_at <= now
                )
                .label("dead_letter_24h"),
            ).select_from(Job)
        )
        .mappings()
        .one()
    )

    stopped = Worker.shutdown_state == "STOPPED"
    stale = Worker.last_heartbeat_at <= now - timedelta(seconds=offline_after_seconds)
    worker_counts = (
        session.execute(
            select(
                func.count().filter(~stopped, ~stale).label("online"),
                func.count().filter(~stopped, stale).label("offline"),
                func.count().filter(stopped).label("stopped"),
            ).select_from(Worker)
        )
        .mappings()
        .one()
    )

    attempts = (
        session.execute(
            select(
                func.count().label("finished_24h"),
                func.count().filter(JobAttempt.outcome == "SUCCEEDED").label("succeeded_24h"),
                func.count().filter(JobAttempt.outcome == "RETRYABLE_ERROR").label("retryable_24h"),
                func.avg(JobAttempt.duration_ms)
                .filter(JobAttempt.outcome == "SUCCEEDED")
                .label("mean_success_duration_ms_24h"),
            )
            .select_from(JobAttempt)
            .where(JobAttempt.finished_at >= since, JobAttempt.finished_at <= now)
        )
        .mappings()
        .one()
    )
    # This measures submission to first claim, including intentional scheduling delay.
    first_claim = session.scalar(
        select(func.avg(func.extract("epoch", JobAttempt.started_at - Job.created_at) * 1000))
        .select_from(JobAttempt)
        .join(Job, Job.id == JobAttempt.job_id)
        .where(
            JobAttempt.attempt_number == 1,
            JobAttempt.started_at >= since,
            JobAttempt.started_at <= now,
        )
    )
    return {
        "evaluated_at": now,
        "window_started_at": since,
        "jobs": dict(counts),
        "workers": dict(worker_counts),
        "attempts": dict(attempts),
        "mean_submission_to_first_claim_ms_24h": first_claim,
    }
