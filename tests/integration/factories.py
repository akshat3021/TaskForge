"""Minimal valid rows; tests override the fields they are about."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from taskforge.db.models import Job, JobAttempt, Project, Worker

NOW = datetime.now(UTC)
LATER = NOW + timedelta(seconds=30)
DEADLINE = NOW + timedelta(seconds=60)


def add(session: Session, row: Any) -> Any:
    session.add(row)
    session.flush()
    return row


def project(session: Session) -> Project:
    return add(session, Project(name="p"))


def worker(session: Session) -> Worker:
    return add(session, Worker(id=uuid.uuid4(), name="w"))


def job(project_id: uuid.UUID, **overrides: Any) -> Job:
    fields: dict[str, Any] = {
        "project_id": project_id,
        "task_type": "math.sum",
        "payload": {"values": [1]},
        "priority": 5,
        "request_fingerprint": "a" * 64,
    }
    return Job(**(fields | overrides))


def running(owner_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "status": "RUNNING",
        "attempt_count": 1,
        "worker_id": owner_id,
        "lease_token": uuid.uuid4(),
        "lease_expires_at": LATER,
        "attempt_deadline_at": DEADLINE,
    }
    return fields | overrides


def attempt(job_id: uuid.UUID, worker_id: uuid.UUID, **overrides: Any) -> JobAttempt:
    fields: dict[str, Any] = {
        "job_id": job_id,
        "worker_id": worker_id,
        "attempt_number": 1,
        "started_at": NOW,
        "deadline_at": DEADLINE,
    }
    return JobAttempt(**(fields | overrides))


FINISHED: dict[str, Any] = {"finished_at": LATER, "outcome": "SUCCEEDED", "duration_ms": 30_000}
