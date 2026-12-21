"""Shared project request budgets and active-job admission index.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

from taskforge.db.safety import require_disposable_database

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("request_window_started_at", sa.DateTime(timezone=True)))
    op.add_column(
        "projects",
        sa.Column(
            "request_window_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_projects_request_window"),
        "projects",
        "(request_window_started_at IS NULL AND request_window_count = 0) OR "
        "(request_window_started_at IS NOT NULL AND request_window_count > 0)",
    )
    op.create_index(
        "ix_jobs_project_active",
        "jobs",
        ["project_id"],
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING', 'RETRY_WAIT')"),
    )


def downgrade() -> None:
    require_disposable_database(op.get_bind())
    op.drop_index("ix_jobs_project_active", table_name="jobs")
    op.drop_constraint(op.f("ck_projects_request_window"), "projects", type_="check")
    op.drop_column("projects", "request_window_count")
    op.drop_column("projects", "request_window_started_at")
