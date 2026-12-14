"""Initial schema.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from taskforge.db.safety import require_disposable_database

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def id_column() -> sa.Column:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def timestamp(name: str, *, nullable: bool = False, default: bool = False) -> sa.Column:
    server_default = sa.text("now()") if default else None
    return sa.Column(
        name, sa.DateTime(timezone=True), nullable=nullable, server_default=server_default
    )


def check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def primary_key(table: str, column: str = "id") -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(column, name=op.f(f"pk_{table}"))


def foreign_key(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}"))


def upgrade() -> None:
    op.create_table(
        "projects",
        id_column(),
        sa.Column("name", sa.Text(), nullable=False),
        timestamp("created_at", default=True),
        primary_key("projects"),
        check("projects", "name_length", "char_length(btrim(name)) BETWEEN 1 AND 200"),
    )
    op.create_table(
        "workers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        timestamp("registered_at", default=True),
        timestamp("last_heartbeat_at", default=True),
        sa.Column("shutdown_state", sa.Text(), server_default="ACTIVE", nullable=False),
        primary_key("workers"),
        check("workers", "name_length", "char_length(name) BETWEEN 1 AND 200"),
        check("workers", "shutdown_state", "shutdown_state IN ('ACTIVE', 'DRAINING', 'STOPPED')"),
    )

    ownership = "worker_id, lease_token, lease_expires_at, attempt_deadline_at"
    op.create_table(
        "jobs",
        id_column(),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.Text(), server_default="QUEUED", nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=False),
        timestamp("available_at", default=True),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        timestamp("lease_expires_at", nullable=True),
        timestamp("attempt_deadline_at", nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("request_fingerprint", sa.Text(), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        timestamp("created_at", default=True),
        timestamp("updated_at", default=True),
        timestamp("completed_at", nullable=True),
        primary_key("jobs"),
        foreign_key("jobs", "project_id", "projects"),
        foreign_key("jobs", "worker_id", "workers"),
        sa.UniqueConstraint(
            "project_id", "idempotency_key", name=op.f("uq_jobs_project_id_idempotency_key")
        ),
        check(
            "jobs",
            "status",
            "status IN ('QUEUED', 'RUNNING', 'RETRY_WAIT', 'SUCCEEDED', 'DEAD_LETTER')",
        ),
        check("jobs", "priority", "priority BETWEEN 0 AND 9"),
        check("jobs", "max_attempts", "max_attempts BETWEEN 1 AND 10"),
        check("jobs", "attempt_count", "attempt_count BETWEEN 0 AND max_attempts"),
        check(
            "jobs",
            "claimable_has_budget",
            "status NOT IN ('QUEUED', 'RETRY_WAIT') OR attempt_count < max_attempts",
        ),
        check("jobs", "queued_unattempted", "(status = 'QUEUED') = (attempt_count = 0)"),
        check(
            "jobs",
            "ownership",
            f"(status = 'RUNNING' AND num_nulls({ownership}) = 0) OR "
            f"(status <> 'RUNNING' AND num_nonnulls({ownership}) = 0)",
        ),
        check("jobs", "lease_within_deadline", "lease_expires_at <= attempt_deadline_at"),
        check(
            "jobs",
            "completed_when_terminal",
            "(status IN ('SUCCEEDED', 'DEAD_LETTER')) = (completed_at IS NOT NULL)",
        ),
        check("jobs", "task_type_length", "char_length(task_type) BETWEEN 1 AND 100"),
        check("jobs", "payload_object", "jsonb_typeof(payload) = 'object'"),
        check("jobs", "idempotency_key_length", "char_length(idempotency_key) BETWEEN 1 AND 200"),
        check("jobs", "fingerprint_sha256", "request_fingerprint ~ '^[0-9a-f]{64}$'"),
        check("jobs", "last_error_length", "char_length(last_error) <= 4000"),
    )
    op.create_index(
        "ix_jobs_claim",
        "jobs",
        [sa.text("priority DESC"), "available_at", "created_at", "id"],
        postgresql_where=sa.text("status IN ('QUEUED', 'RETRY_WAIT')"),
    )
    op.create_index(
        "ix_jobs_lease_expiry",
        "jobs",
        ["lease_expires_at"],
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.create_index(
        "ix_jobs_project_created",
        "jobs",
        ["project_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )

    op.create_table(
        "job_attempts",
        id_column(),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("worker_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        timestamp("started_at", default=True),
        timestamp("deadline_at"),
        timestamp("finished_at", nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
        primary_key("job_attempts"),
        foreign_key("job_attempts", "job_id", "jobs"),
        foreign_key("job_attempts", "worker_id", "workers"),
        sa.UniqueConstraint(
            "job_id", "attempt_number", name=op.f("uq_job_attempts_job_id_attempt_number")
        ),
        sa.UniqueConstraint("job_id", "id", name=op.f("uq_job_attempts_job_id_id")),
        check("job_attempts", "attempt_number", "attempt_number BETWEEN 1 AND 10"),
        check("job_attempts", "deadline_after_start", "deadline_at > started_at"),
        check("job_attempts", "finish_after_start", "finished_at >= started_at"),
        check(
            "job_attempts",
            "completion_fields",
            "num_nulls(finished_at, outcome, duration_ms) IN (0, 3)",
        ),
        check("job_attempts", "error_when_finished", "error IS NULL OR finished_at IS NOT NULL"),
        check(
            "job_attempts",
            "outcome",
            "outcome IN ('SUCCEEDED', 'RETRYABLE_ERROR', 'PERMANENT_ERROR', "
            "'LEASE_EXPIRED', 'DEADLINE_EXCEEDED')",
        ),
        check("job_attempts", "duration", "duration_ms >= 0"),
        check("job_attempts", "error_length", "char_length(error) <= 4000"),
    )
    op.create_index(
        "uq_job_attempts_open",
        "job_attempts",
        ["job_id"],
        unique=True,
        postgresql_where=sa.text("finished_at IS NULL"),
    )

    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        timestamp("created_at", default=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        primary_key("job_events"),
        foreign_key("job_events", "job_id", "jobs"),
        sa.ForeignKeyConstraint(
            ["job_id", "attempt_id"],
            ["job_attempts.job_id", "job_attempts.id"],
            name=op.f("fk_job_events_attempt_same_job"),
        ),
        check("job_events", "event_type_length", "char_length(event_type) BETWEEN 1 AND 64"),
        check("job_events", "metadata_object", "jsonb_typeof(metadata) = 'object'"),
        check("job_events", "metadata_size", "octet_length(metadata::text) <= 4096"),
    )
    op.create_index("ix_job_events_job_id_id", "job_events", ["job_id", "id"])

    op.create_table(
        "api_keys",
        sa.Column("key_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("secret_digest", sa.LargeBinary(), nullable=False),
        timestamp("created_at", default=True),
        timestamp("expires_at", nullable=True),
        timestamp("revoked_at", nullable=True),
        primary_key("api_keys", "key_id"),
        foreign_key("api_keys", "project_id", "projects"),
        check("api_keys", "key_id_length", "char_length(key_id) BETWEEN 1 AND 64"),
        check("api_keys", "digest_sha256", "octet_length(secret_digest) = 32"),
        check("api_keys", "expiry_after_creation", "expires_at > created_at"),
        check("api_keys", "revocation_after_creation", "revoked_at >= created_at"),
    )


def downgrade() -> None:
    require_disposable_database(op.get_bind())
    for table in ("api_keys", "job_events", "job_attempts", "jobs", "workers", "projects"):
        op.drop_table(table)
