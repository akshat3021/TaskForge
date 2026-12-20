"""Helpers for tests that run workers against the disposable database."""

import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.dev_project import DEV_PROJECT_ID
from taskforge.db.models import Job, JobAttempt, JobEvent, Worker
from taskforge.jobs.execution import ClaimedAttempt, claim_next_job, register_worker
from taskforge.jobs.registry import TASKS
from taskforge.worker import runner

from . import factories

Sessions = sessionmaker[Session]
SUM = {"values": [10, 20, 30, 40]}


def fast(test_settings: Settings, **overrides: Any) -> Settings:
    """Short worker timings and generous waits so loaded machines do not cause flakes."""
    values: dict[str, Any] = {
        "enabled_tasks": frozenset(TASKS),
        "db_pool_timeout_seconds": 30,
        "db_connect_timeout_seconds": 30,
        "db_lock_timeout_ms": 20_000,
        "db_statement_timeout_ms": 30_000,
        "worker_control_statement_timeout_ms": 30_000,
        "worker_poll_min_seconds": 0.05,
        "worker_poll_max_seconds": 0.1,
    }
    return test_settings.model_copy(update=values | overrides)


def add_job(database: Sessions, task_type: str = "math.sum", **fields: Any) -> uuid.UUID:
    payload = fields.pop("payload", SUM if task_type == "math.sum" else {})
    with database.begin() as session:
        row = factories.job(DEV_PROJECT_ID, task_type=task_type, payload=payload, **fields)
        session.add(row)
        session.flush()
        return row.id


@contextmanager
def open_worker(settings: Settings, name: str = "test-worker") -> Iterator[runner.WorkerContext]:
    ctx = runner.open_worker(settings, name)
    try:
        assert runner.start(ctx)
        yield ctx
    finally:
        runner.close_worker(ctx)


def claim(ctx: runner.WorkerContext) -> ClaimedAttempt | None:
    return claim_next_job(ctx.sessions, ctx.id, ctx.task_types, ctx.settings.worker_lease_seconds)


def register(sessions: Sessions) -> uuid.UUID:
    worker_id = uuid.uuid4()
    register_worker(sessions, worker_id, "helper")
    return worker_id


def job_row(database: Sessions, job_id: uuid.UUID) -> Job:
    with database() as session:
        return session.get_one(Job, job_id)


def attempts_of(database: Sessions, job_id: uuid.UUID) -> list[JobAttempt]:
    with database() as session:
        query = (
            select(JobAttempt)
            .where(JobAttempt.job_id == job_id)
            .order_by(JobAttempt.attempt_number)
        )
        return list(session.scalars(query))


def events_of(database: Sessions, job_id: uuid.UUID) -> list[JobEvent]:
    with database() as session:
        query = select(JobEvent).where(JobEvent.job_id == job_id).order_by(JobEvent.id)
        return list(session.scalars(query))


def database_time(database: Sessions) -> datetime:
    with database() as session:
        return session.scalar(select(func.clock_timestamp()))


def set_job(database: Sessions, job_id: uuid.UUID, **values: Any) -> None:
    with database.begin() as session:
        session.execute(update(Job).where(Job.id == job_id).values(**values))


def idle_in_transaction(database: Sessions) -> int:
    with database() as session:
        return session.execute(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND state LIKE 'idle in transaction%'"
            )
        ).scalar_one()


def wait_for(condition: Any, timeout: float = 30) -> None:
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.02)


def control_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "lease-control" and t.is_alive()]


class Background:
    """Run a function on a thread and re-raise its failure when joined."""

    def __init__(self, function: Any) -> None:
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(function,), daemon=True)
        self.thread.start()

    def _run(self, function: Any) -> None:
        try:
            function()
        except BaseException as error:  # Surface the thread's failure in the test.
            self.error = error

    def join(self, timeout: float = 30) -> None:
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "background work did not finish"
        if self.error:
            raise self.error


def worker_row(database: Sessions, worker_id: uuid.UUID) -> Worker:
    with database() as session:
        return session.get_one(Worker, worker_id)


def add_worker(
    database: Sessions,
    state: str,
    heartbeat: datetime,
    registered: datetime | None = None,
    **kw: Any,
) -> uuid.UUID:
    with database.begin() as session:
        row = Worker(
            id=uuid.uuid4(),
            name=kw.pop("name", "w"),
            shutdown_state=state,
            last_heartbeat_at=heartbeat,
            registered_at=registered or heartbeat,
            **kw,
        )
        session.add(row)
        return row.id
