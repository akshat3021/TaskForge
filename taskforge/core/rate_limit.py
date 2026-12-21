"""A bounded, shared fixed-window budget for authenticated project requests."""

import math
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from taskforge.db.models import Project
from taskforge.jobs.errors import RequestRejected

_WINDOW = timedelta(minutes=1)


def admit_request(sessions: sessionmaker[Session], project_id: UUID, limit: int) -> None:
    """Commit one request admission before dispatch; denied requests do not extend the window."""
    with sessions.begin() as session:
        project = session.scalar(
            select(Project).where(Project.id == project_id).with_for_update(key_share=True)
        )
        if project is None:
            raise RequestRejected(401, "invalid_api_key", "A valid API key is required")
        # Sample after the lock, not before a potentially long lock wait.
        now = session.scalar(select(func.clock_timestamp()))
        started = project.request_window_started_at
        if started is None or now >= started + _WINDOW:
            project.request_window_started_at = now
            project.request_window_count = 1
        elif project.request_window_count >= limit:
            remaining = math.ceil((started + _WINDOW - now).total_seconds())
            raise RequestRejected(
                429,
                "request_rate_limit",
                "Project request rate limit reached",
                retry_after=max(1, remaining),
            )
        else:
            project.request_window_count += 1
