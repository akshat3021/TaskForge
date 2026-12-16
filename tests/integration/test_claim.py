"""Atomic claiming on real PostgreSQL."""

import dataclasses
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.models import Job, JobAttempt
from taskforge.jobs.execution import ClaimOutcomeUnknown
from taskforge.jobs.registry import TASKS
from taskforge.worker import runner

from .workers import (
    add_job,
    attempts_of,
    claim,
    database_time,
    events_of,
    fast,
    job_row,
    open_worker,
)


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    return fast(test_settings)


def test_claim_establishes_ownership_attempt_and_event_atomically(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database)
    with open_worker(settings) as ctx:
        claimed = claim(ctx)

    assert claimed is not None
    job = job_row(database, job_id)
    [attempt] = attempts_of(database, job_id)
    [event] = events_of(database, job_id)
    assert (job.status, job.attempt_count) == ("RUNNING", 1)
    assert (job.worker_id, job.lease_token) == (claimed.worker_id, claimed.lease_token)
    assert job.attempt_deadline_at == attempt.started_at + timedelta(seconds=60)
    assert job.lease_expires_at == attempt.started_at + timedelta(seconds=30)
    assert job.lease_expires_at <= job.attempt_deadline_at
    assert (attempt.attempt_number, attempt.worker_id, attempt.finished_at) == (
        1,
        job.worker_id,
        None,
    )
    assert attempt.deadline_at == job.attempt_deadline_at
    assert (event.event_type, event.attempt_id) == ("CLAIMED", attempt.id)
    assert (claimed.attempt_id, claimed.payload) == (attempt.id, job.payload)


def test_lease_is_capped_by_the_task_runtime(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(
        TASKS, "math.sum", dataclasses.replace(TASKS["math.sum"], max_runtime_seconds=10)
    )
    add_job(database)
    with open_worker(settings) as ctx:
        claimed = claim(ctx)

    assert claimed is not None
    assert claimed.lease_expires_at == claimed.deadline_at  # 10 s, not 30 s.


def test_only_due_claimable_jobs_are_claimed(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    future = database_time(database) + timedelta(hours=1)
    add_job(database, available_at=future)
    add_job(database, status="RETRY_WAIT", attempt_count=1, available_at=future)
    add_job(database, status="SUCCEEDED", attempt_count=1, completed_at=future)
    add_job(database, status="DEAD_LETTER", attempt_count=3, completed_at=future)
    due_retry = add_job(database, status="RETRY_WAIT", attempt_count=2)

    with open_worker(settings) as ctx:
        first, second = claim(ctx), claim(ctx)

    assert first is not None
    assert (first.job_id, first.attempt_number, second) == (due_retry, 3, None)


def test_a_job_is_not_claimed_twice_and_exhausted_jobs_cannot_exist(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    add_job(database)
    with open_worker(settings) as ctx:
        assert claim(ctx) is not None
        assert claim(ctx) is None  # RUNNING jobs are not eligible.
    with pytest.raises(DBAPIError, match="claimable_has_budget"):  # The schema forbids the rest.
        add_job(database, status="RETRY_WAIT", attempt_count=3, max_attempts=3)


def test_claims_follow_priority_then_schedule_then_creation(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    base = database_time(database) - timedelta(hours=1)
    low = add_job(database, priority=1, available_at=base)
    high_late = add_job(database, priority=9, available_at=base + timedelta(minutes=5))
    high_early = add_job(database, priority=9, available_at=base)
    middle = add_job(database, priority=5, available_at=base)

    with open_worker(settings) as ctx:
        order = [claim(ctx).job_id for _ in range(4)]

    assert order == [high_early, high_late, middle, low]


def test_workers_never_claim_task_types_they_do_not_run(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    unsupported = add_job(database, "text.sha256", payload={"text": "x"}, priority=9)
    supported = add_job(database, priority=1)

    with open_worker(settings.model_copy(update={"enabled_tasks": frozenset({"math.sum"})})) as ctx:
        claimed = claim(ctx)
        assert claim(ctx) is None

    assert claimed is not None
    assert claimed.job_id == supported
    assert job_row(database, unsupported).status == "QUEUED"  # Left alone, not dead-lettered.


def test_locked_jobs_are_skipped(
    settings: Settings, engine: Engine, database: sessionmaker[Session]
) -> None:
    top = add_job(database, priority=9)
    other = add_job(database, priority=1)

    with open_worker(settings) as ctx, engine.connect() as holder:
        holder.execute(select(Job.id).where(Job.id == top).with_for_update())
        claimed = claim(ctx)  # Does not wait for the locked top job.
        holder.rollback()

    assert claimed is not None
    assert claimed.job_id == other


def test_concurrent_workers_never_claim_the_same_job(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    jobs = {add_job(database) for _ in range(20)}
    contexts = [runner.open_worker(settings, f"w{n}") for n in range(8)]
    start = threading.Barrier(8)

    def drain(ctx: runner.WorkerContext) -> list[uuid.UUID]:
        runner.start(ctx)
        start.wait(timeout=30)
        won = []
        while (claimed := claim(ctx)) is not None:
            won.append(claimed.job_id)
        return won

    try:
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(drain, contexts))
    finally:
        for ctx in contexts:
            runner.close_worker(ctx)

    claimed = [job for won in results for job in won]
    assert sorted(claimed) == sorted(jobs)  # Every job once, none twice, none lost.
    with database() as session:
        assert session.scalar(select(func.count()).select_from(JobAttempt)) == 20
        open_attempts = select(JobAttempt.job_id).where(JobAttempt.finished_at.is_(None))
        assert len(set(session.scalars(open_attempts))) == 20


def test_a_failed_claim_rolls_back_every_related_record(
    settings: Settings, engine: Engine, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE FUNCTION refuse_event() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'refused'; END $$"
        )
        connection.exec_driver_sql(
            "CREATE TRIGGER refuse_event BEFORE INSERT ON job_events "
            "FOR EACH ROW EXECUTE FUNCTION refuse_event()"
        )
    try:
        with open_worker(settings) as ctx:
            # A definite failure, not reported as an unknown commit outcome.
            with pytest.raises(DBAPIError):
                claim(ctx)
            assert all(e.pool.checkedout() == 0 for e in ctx.engines)
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP FUNCTION refuse_event() CASCADE")

    job = job_row(database, job_id)
    assert (job.status, job.attempt_count, job.worker_id, job.lease_token) == (
        "QUEUED",
        0,
        None,
        None,
    )
    assert attempts_of(database, job_id) == []
    assert events_of(database, job_id) == []


def test_an_unacknowledged_claim_commit_never_runs_the_handler(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = add_job(database)
    ran = []
    spy = dataclasses.replace(TASKS["math.sum"], handler=lambda *args: ran.append(args) or {})
    monkeypatch.setitem(TASKS, "math.sum", spy)
    real_commit = Session.commit

    def commit_then_lose_the_connection(session: Session) -> None:
        real_commit(session)
        raise OperationalError("COMMIT", None, Exception("connection lost"))

    with open_worker(settings) as ctx, monkeypatch.context() as patch:
        patch.setattr(Session, "commit", commit_then_lose_the_connection)
        with pytest.raises(ClaimOutcomeUnknown):
            runner.process_one(ctx)

    assert ran == []
    job = job_row(database, job_id)  # The claim did commit: abandoned until Phase 2C recovery.
    assert (job.status, job.attempt_count) == ("RUNNING", 1)
    assert len(attempts_of(database, job_id)) == 1


def test_a_claim_waits_for_nothing_it_does_not_need(
    settings: Settings, engine: Engine, database: sessionmaker[Session]
) -> None:
    """With the only job locked, claiming returns at once instead of blocking."""
    job_id = add_job(database)
    with open_worker(settings) as ctx, engine.connect() as holder:
        holder.execute(select(Job.id).where(Job.id == job_id).with_for_update())
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(claim, ctx).result(timeout=10)
        holder.rollback()

    assert result is None
