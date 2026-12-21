"""Phase 4B: real PostgreSQL disconnects at controlled transaction boundaries.

Never stop a shared PostgreSQL service. Kill only the exact backend borrowed by
this test, after checking the disposable database marker and backend identity.
"""

import threading
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.safety import require_disposable_database
from taskforge.jobs.execution import (
    ClaimedAttempt,
    FinalizationOutcomeUnknown,
    Outcome,
    finish_attempt,
    renew_lease,
)
from taskforge.jobs.recovery import recover_expired_jobs
from taskforge.main import create_app
from taskforge.worker import runner

from ..client import get, request
from .workers import (
    add_job,
    attempts_of,
    claim,
    database_time,
    events_of,
    fast,
    job_row,
    open_worker,
    set_job,
)

Sessions = sessionmaker[Session]
SUCCESS = Outcome("succeeded", {"sum": 100})


def terminate_backend(engine: Engine, pid: int) -> None:
    """Wait for termination of this test's same-user, same-database backend."""
    with engine.connect() as control:
        require_disposable_database(control)
        killed = control.execute(
            text(
                "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity "
                "WHERE pid = :pid AND datname = current_database() "
                "AND usename = current_user AND pid <> pg_backend_pid() "
                "AND backend_type = 'client backend'"
            ),
            {"pid": pid},
        ).scalar_one_or_none()
        assert killed is True, "disposable test backend did not terminate"


def kill_transaction(engine: Engine, session: Session) -> None:
    # Recovery uses a transaction context, whose before_commit precedes autoflush.
    # Flush first so the real server rolls back all staged changes, not just reads.
    session.flush()
    pid = session.connection().execute(text("SELECT pg_backend_pid()")).scalar_one()
    terminate_backend(engine, pid)


def expire(database: Sessions, job_id: UUID) -> None:
    set_job(database, job_id, lease_expires_at=database_time(database) - timedelta(seconds=1))


def assert_terminal_success(database: Sessions, job_id: UUID) -> None:
    job = job_row(database, job_id)
    assert job.status == "SUCCEEDED"
    assert job.result == {"sum": 100}
    assert job.completed_at is not None
    assert (job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at) == (
        None,
        None,
        None,
        None,
    )
    attempts = attempts_of(database, job_id)
    assert len(attempts) == job.attempt_count
    assert all(attempt.finished_at is not None for attempt in attempts)


def test_worker_reconnects_after_real_claim_commit_disconnect(
    test_settings: Settings, database: Sessions, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = add_job(database)
    killed = False
    executed: list[UUID] = []
    real_handler = runner.run_handler

    def record_handler(attempt: ClaimedAttempt, cancel: threading.Event) -> Outcome | None:
        executed.append(attempt.job_id)
        return real_handler(attempt, cancel)

    monkeypatch.setattr(runner, "run_handler", record_handler)
    real_sleep = runner.sleep_unless
    backoffs: list[float] = []

    def bounded_sleep(stop: threading.Event, seconds: float) -> bool:
        backoffs.append(seconds)
        assert len(backoffs) <= 5, "worker did not recover from the one-shot disconnect"
        return real_sleep(stop, seconds)

    monkeypatch.setattr(runner, "sleep_unless", bounded_sleep)

    with open_worker(fast(test_settings)) as ctx:

        def disconnect_claim(session: Session) -> None:
            nonlocal killed
            # The loop first performs recovery (a no-op here). Target only a
            # transaction that has staged ownership of our job.
            status = session.execute(
                text("SELECT status FROM jobs WHERE id = :id"), {"id": job_id}
            ).scalar_one()
            if not killed and status == "RUNNING":
                killed = True
                kill_transaction(engine, session)

        event.listen(ctx.sessions, "before_commit", disconnect_claim)
        try:
            runner.run_loop(ctx, exit_when_idle=True)
        finally:
            event.remove(ctx.sessions, "before_commit", disconnect_claim)

        assert all(pool.pool.checkedout() == 0 for pool in ctx.engines)

    assert killed
    assert backoffs and all(delay > 0 for delay in backoffs)
    assert executed == [job_id]
    assert_terminal_success(database, job_id)
    assert job_row(database, job_id).attempt_count == 1
    assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED", "SUCCEEDED"]


def test_finalization_disconnect_rolls_back_then_recovery_fences_old_owner(
    test_settings: Settings, database: Sessions, engine: Engine
) -> None:
    job_id = add_job(database, max_attempts=2)
    with open_worker(fast(test_settings), "old") as old:
        first = claim(old)
        assert first is not None

        def disconnect(session: Session) -> None:
            kill_transaction(engine, session)

        event.listen(old.sessions, "before_commit", disconnect)
        try:
            with pytest.raises(FinalizationOutcomeUnknown):
                finish_attempt(old.sessions, first, SUCCESS)
        finally:
            event.remove(old.sessions, "before_commit", disconnect)

        before = job_row(database, job_id)
        assert (before.status, before.lease_token, before.result) == (
            "RUNNING",
            first.lease_token,
            None,
        )
        [attempt] = attempts_of(database, job_id)
        assert attempt.finished_at is None and attempt.outcome is None
        assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED"]

        # Deterministic lease expiry; no sleeping or change to production clocks.
        expire(database, job_id)
        assert recover_expired_jobs(database, 10) == 1
        set_job(database, job_id, available_at=database_time(database) - timedelta(seconds=1))
        with open_worker(fast(test_settings), "survivor") as new:
            second = claim(new)
            assert second is not None
            assert second.attempt_number == 2
            assert second.lease_token != first.lease_token
            assert not renew_lease(old.sessions, first, 30)
            assert not finish_attempt(old.sessions, first, Outcome("succeeded", {"sum": 999}))
            assert finish_attempt(new.sessions, second, SUCCESS)

    assert_terminal_success(database, job_id)
    assert [a.outcome for a in attempts_of(database, job_id)] == ["LEASE_EXPIRED", "SUCCEEDED"]
    assert [e.event_type for e in events_of(database, job_id)] == [
        "CLAIMED",
        "RETRY_SCHEDULED",
        "CLAIMED",
        "SUCCEEDED",
    ]


def test_recovery_batch_disconnect_preserves_committed_progress(
    test_settings: Settings, database: Sessions, engine: Engine
) -> None:
    ids = [add_job(database, max_attempts=1, priority=9 - i) for i in range(3)]
    with open_worker(fast(test_settings)) as ctx:
        for job_id in ids:
            attempt = claim(ctx)
            assert attempt is not None and attempt.job_id == job_id

    now = database_time(database)
    for i, job_id in enumerate(ids):
        set_job(database, job_id, lease_expires_at=now - timedelta(seconds=3 - i))

    sessions = sessionmaker(engine, expire_on_commit=False)
    commits = 0

    def disconnect_second(session: Session) -> None:
        nonlocal commits
        commits += 1
        if commits == 2:
            kill_transaction(engine, session)

    event.listen(sessions, "before_commit", disconnect_second)
    try:
        with pytest.raises(DBAPIError):
            recover_expired_jobs(sessions, 10)
    finally:
        event.remove(sessions, "before_commit", disconnect_second)

    assert commits == 2
    assert [job_row(database, job_id).status for job_id in ids] == [
        "DEAD_LETTER",
        "RUNNING",
        "RUNNING",
    ]
    assert recover_expired_jobs(sessions, 10) == 2
    assert recover_expired_jobs(sessions, 10) == 0
    for job_id in ids:
        job = job_row(database, job_id)
        assert job.status == "DEAD_LETTER"
        assert job.attempt_count == 1
        assert job.completed_at is not None
        assert job.worker_id is None and job.lease_token is None
        assert job.lease_expires_at is None and job.attempt_deadline_at is None
        [attempt] = attempts_of(database, job_id)
        assert attempt.outcome == "LEASE_EXPIRED"
        assert attempt.finished_at is not None
        assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED", "DEAD_LETTERED"]


def test_api_reconnects_after_idle_pool_backend_is_killed(
    test_settings: Settings, database: Sessions, engine: Engine
) -> None:
    settings = fast(test_settings, db_pool_size=1, db_max_overflow=0)
    app = create_app(settings)
    try:
        assert get(app, "/health/ready").status_code == 200
        with app.state.engine.connect() as connection:
            before = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        # The dead connection remains in the pool; the next checkout must pre-ping.
        terminate_backend(engine, before)
        assert get(app, "/health/ready").status_code == 200
        with app.state.engine.connect() as connection:
            after = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        assert after != before
        payload = {"task_type": "math.sum", "payload": {"values": [10, 20, 30, 40]}}
        response = request(
            app, "POST", "/api/v1/jobs", json=payload, headers={"Idempotency-Key": "fault"}
        )
        assert response.status_code == 202, response.text
        replay = request(
            app, "POST", "/api/v1/jobs", json=payload, headers={"Idempotency-Key": "fault"}
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["id"] == response.json()["id"]
        job_id = UUID(response.json()["id"])
        assert job_row(database, job_id).status == "QUEUED"
        assert [e.event_type for e in events_of(database, job_id)] == ["SUBMITTED"]
        assert app.state.engine.pool.checkedout() == 0
    finally:
        app.state.engine.dispose()


def test_readiness_reports_real_connection_loss_then_recovers(
    test_settings: Settings, database: Sessions, engine: Engine
) -> None:
    app = create_app(fast(test_settings))
    killed = False

    def disconnect_readiness(conn, cursor, statement, parameters, context, executemany):
        nonlocal killed
        if not killed and statement == "SELECT version_num FROM alembic_version":
            killed = True
            # The PID is from the checked-out driver connection, not a global query.
            pid = conn.connection.driver_connection.info.backend_pid
            terminate_backend(engine, pid)

    event.listen(app.state.engine, "before_cursor_execute", disconnect_readiness)
    try:
        failed = get(app, "/health/ready")
        assert killed
        assert failed.status_code == 503
        assert failed.json() == {"status": "unavailable"}
        assert get(app, "/health/live").json() == {"status": "ok"}
        ready = get(app, "/health/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready"}
        assert app.state.engine.pool.checkedout() == 0
    finally:
        event.remove(app.state.engine, "before_cursor_execute", disconnect_readiness)
        app.state.engine.dispose()
