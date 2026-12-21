"""ORM schema. Changes here need a matching Alembic migration (tests compare the two).

Constraints enforce what a single row can express. Valid state *transitions* must be
enforced by the transactional service operations added in later phases.
No relationships are declared yet, so flush parent rows before their children.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    LargeBinary,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Upper bound on attempts per job, including the first.
MAX_ATTEMPTS_LIMIT = 10


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    RETRY_WAIT = "RETRY_WAIT"
    SUCCEEDED = "SUCCEEDED"
    DEAD_LETTER = "DEAD_LETTER"


_OWNERSHIP = "worker_id, lease_token, lease_expires_at, attempt_deadline_at"
_NEW_UUID = text("gen_random_uuid()")


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012 - SQLAlchemy's declarative configuration.
        str: Text,
        uuid.UUID: Uuid,
        datetime: DateTime(timezone=True),
    }


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint(
            "(request_window_started_at IS NULL AND request_window_count = 0) OR "
            "(request_window_started_at IS NOT NULL AND request_window_count > 0)",
            name="request_window",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=_NEW_UUID)
    name: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    request_window_started_at: Mapped[datetime | None]
    request_window_count: Mapped[int] = mapped_column(server_default=text("0"))


class Worker(Base):
    """One worker process instance; the process generates its own ID."""

    __tablename__ = "workers"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 200", name="name_length"),
        CheckConstraint(
            "shutdown_state IN ('ACTIVE', 'DRAINING', 'STOPPED')", name="shutdown_state"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    registered_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_heartbeat_at: Mapped[datetime] = mapped_column(server_default=func.now())
    shutdown_state: Mapped[str] = mapped_column(server_default="ACTIVE")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=_NEW_UUID)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    task_type: Mapped[str]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(server_default=JobStatus.QUEUED.value)
    priority: Mapped[int] = mapped_column(SmallInteger)
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    attempt_count: Mapped[int] = mapped_column(server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(server_default=text("3"))
    worker_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workers.id"))
    lease_token: Mapped[uuid.UUID | None]
    lease_expires_at: Mapped[datetime | None]
    attempt_deadline_at: Mapped[datetime | None]
    idempotency_key: Mapped[str | None]
    request_fingerprint: Mapped[str]
    # none_as_null: Python None must be SQL NULL, not the JSON value `null`.
    result: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    completed_at: Mapped[datetime | None]

    # A CHECK passes when its expression is NULL. Conditions below that must not be
    # bypassed by NULL use NOT NULL columns, IS NULL or num_nulls().
    __table_args__ = (
        UniqueConstraint("project_id", "idempotency_key"),
        CheckConstraint(
            "status IN ('QUEUED', 'RUNNING', 'RETRY_WAIT', 'SUCCEEDED', 'DEAD_LETTER')",
            name="status",
        ),
        CheckConstraint("priority BETWEEN 0 AND 9", name="priority"),
        CheckConstraint(f"max_attempts BETWEEN 1 AND {MAX_ATTEMPTS_LIMIT}", name="max_attempts"),
        CheckConstraint("attempt_count BETWEEN 0 AND max_attempts", name="attempt_count"),
        CheckConstraint(
            "status NOT IN ('QUEUED', 'RETRY_WAIT') OR attempt_count < max_attempts",
            name="claimable_has_budget",
        ),
        CheckConstraint("(status = 'QUEUED') = (attempt_count = 0)", name="queued_unattempted"),
        CheckConstraint(
            f"(status = 'RUNNING' AND num_nulls({_OWNERSHIP}) = 0) OR "
            f"(status <> 'RUNNING' AND num_nonnulls({_OWNERSHIP}) = 0)",
            name="ownership",
        ),
        # NULL (passing) only when ownership is absent, which `ownership` governs.
        CheckConstraint("lease_expires_at <= attempt_deadline_at", name="lease_within_deadline"),
        CheckConstraint(
            "(status IN ('SUCCEEDED', 'DEAD_LETTER')) = (completed_at IS NOT NULL)",
            name="completed_when_terminal",
        ),
        CheckConstraint("char_length(task_type) BETWEEN 1 AND 100", name="task_type_length"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 200", name="idempotency_key_length"
        ),
        CheckConstraint("request_fingerprint ~ '^[0-9a-f]{64}$'", name="fingerprint_sha256"),
        CheckConstraint("char_length(last_error) <= 4000", name="last_error_length"),
    )


Index(
    "ix_jobs_claim",
    Job.priority.desc(),
    Job.available_at,
    Job.created_at,
    Job.id,
    postgresql_where=text("status IN ('QUEUED', 'RETRY_WAIT')"),
)
Index("ix_jobs_lease_expiry", Job.lease_expires_at, postgresql_where=text("status = 'RUNNING'"))
Index("ix_jobs_project_created", Job.project_id, Job.created_at.desc(), Job.id.desc())
ACTIVE_JOB_PREDICATE = "status IN ('QUEUED', 'RUNNING', 'RETRY_WAIT')"
Index("ix_jobs_project_active", Job.project_id, postgresql_where=text(ACTIVE_JOB_PREDICATE))


class JobAttempt(Base):
    __tablename__ = "job_attempts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=_NEW_UUID)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    worker_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workers.id"))
    attempt_number: Mapped[int]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    deadline_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    outcome: Mapped[str | None]
    error: Mapped[str | None]
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)

    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number"),
        # Redundant with the primary key, but required as the target of job_events' FK.
        UniqueConstraint("job_id", "id"),
        CheckConstraint(
            f"attempt_number BETWEEN 1 AND {MAX_ATTEMPTS_LIMIT}", name="attempt_number"
        ),
        CheckConstraint("deadline_at > started_at", name="deadline_after_start"),
        CheckConstraint("finished_at >= started_at", name="finish_after_start"),
        CheckConstraint(
            "num_nulls(finished_at, outcome, duration_ms) IN (0, 3)", name="completion_fields"
        ),
        CheckConstraint("error IS NULL OR finished_at IS NOT NULL", name="error_when_finished"),
        CheckConstraint(
            "outcome IN ('SUCCEEDED', 'RETRYABLE_ERROR', 'PERMANENT_ERROR', "
            "'LEASE_EXPIRED', 'DEADLINE_EXCEEDED')",
            name="outcome",
        ),
        CheckConstraint("duration_ms >= 0", name="duration"),
        CheckConstraint("char_length(error) <= 4000", name="error_length"),
    )


Index(
    "uq_job_attempts_open",
    JobAttempt.job_id,
    unique=True,
    postgresql_where=text("finished_at IS NULL"),
)


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"))
    attempt_id: Mapped[uuid.UUID | None]
    event_type: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # "metadata" is reserved on declarative classes.
    details: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        # Ties an event's attempt to the same job; skipped when attempt_id is NULL.
        ForeignKeyConstraint(
            ["job_id", "attempt_id"],
            ["job_attempts.job_id", "job_attempts.id"],
            name="fk_job_events_attempt_same_job",
        ),
        CheckConstraint("char_length(event_type) BETWEEN 1 AND 64", name="event_type_length"),
        CheckConstraint("jsonb_typeof(metadata) = 'object'", name="metadata_object"),
        CheckConstraint("octet_length(metadata::text) <= 4096", name="metadata_size"),
    )


Index("ix_job_events_job_id_id", JobEvent.job_id, JobEvent.id)


class ApiKey(Base):
    __tablename__ = "api_keys"

    key_id: Mapped[str] = mapped_column(primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    secret_digest: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]

    __table_args__ = (
        CheckConstraint("char_length(key_id) BETWEEN 1 AND 64", name="key_id_length"),
        CheckConstraint("octet_length(secret_digest) = 32", name="digest_sha256"),
        CheckConstraint("expires_at > created_at", name="expiry_after_creation"),
        CheckConstraint("revoked_at >= created_at", name="revocation_after_creation"),
    )
