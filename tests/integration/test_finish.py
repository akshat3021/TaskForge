"""Lease renewal and guarded finalization on real PostgreSQL."""

import dataclasses
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.models import Job, JobAttempt, Worker
from taskforge.jobs.execution import (
    ClaimedAttempt,
    FinalizationOutcomeUnknown,
    Outcome,
    finish_attempt,
    renew_lease,
)
from taskforge.jobs.registry import TASKS

from .conftest import wait_until_blocked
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

SUCCESS = Outcome("succeeded", result={"sum": 100})
RETRY = Outcome("retryable_error", error="Deliberate failure on attempt 1")
PERMANENT = Outcome("permanent_error", error="Deliberate permanent failure")


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    return fast(test_settings, worker_lease_seconds=1, worker_renew_interval_seconds=0.3)


@pytest.fixture
def claimed(
    settings: Settings, database: sessionmaker[Session]
) -> tuple[ClaimedAttempt, sessionmaker[Session]]:
    add_job(database)
    with open_worker(settings) as ctx:
        claim_ = claim(ctx)
        assert claim_ is not None
        yield claim_, ctx.sessions


def assert_untouched(database: sessionmaker[Session], claim_: ClaimedAttempt) -> None:
    job = job_row(database, claim_.job_id)
    assert (job.status, job.lease_token, job.worker_id) == (
        "RUNNING",
        claim_.lease_token,
        claim_.worker_id,
    )
    [attempt] = attempts_of(database, claim_.job_id)
    assert (attempt.finished_at, attempt.outcome) == (None, None)
    assert [e.event_type for e in events_of(database, claim_.job_id)] == ["CLAIMED"]


def test_success_records_result_history_and_clears_ownership(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed

    assert finish_attempt(sessions, claim_, SUCCESS) is True

    job = job_row(database, claim_.job_id)
    [attempt] = attempts_of(database, claim_.job_id)
    events = events_of(database, claim_.job_id)
    assert (job.status, job.result, job.last_error) == ("SUCCEEDED", {"sum": 100}, None)
    assert job.completed_at == attempt.finished_at
    assert [job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at] == [
        None
    ] * 4
    assert (attempt.outcome, attempt.worker_id) == ("SUCCEEDED", claim_.worker_id)
    assert attempt.duration_ms is not None
    assert attempt.duration_ms >= 0
    assert attempt.deadline_at == claim_.deadline_at  # History keeps the deadline.
    assert [(e.event_type, e.attempt_id) for e in events] == [
        ("CLAIMED", attempt.id),
        ("SUCCEEDED", attempt.id),
    ]


def test_permanent_error_dead_letters_without_retry(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed

    assert finish_attempt(sessions, claim_, PERMANENT)

    job = job_row(database, claim_.job_id)
    assert (job.status, job.last_error) == ("DEAD_LETTER", PERMANENT.error)
    assert job.completed_at is not None
    assert attempts_of(database, claim_.job_id)[0].outcome == "PERMANENT_ERROR"
    assert events_of(database, claim_.job_id)[-1].details == {
        "attempt": 1,
        "reason": "permanent_error",
    }


def test_retryable_error_schedules_a_bounded_retry_that_can_be_claimed_again(
    settings: Settings, claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed

    assert finish_attempt(sessions, claim_, RETRY)

    job = job_row(database, claim_.job_id)
    assert (job.status, job.attempt_count, job.completed_at) == ("RETRY_WAIT", 1, None)
    assert job.last_error == RETRY.error
    assert timedelta(seconds=1) <= job.available_at - job.updated_at <= timedelta(seconds=2)
    assert [job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at] == [
        None
    ] * 4
    assert attempts_of(database, claim_.job_id)[0].outcome == "RETRYABLE_ERROR"
    assert events_of(database, claim_.job_id)[-1].event_type == "RETRY_SCHEDULED"

    with open_worker(settings) as ctx:
        assert claim(ctx) is None  # Not yet due.
        set_job(database, claim_.job_id, available_at=database_time(database))
        again = claim(ctx)

    assert again is not None
    assert (again.job_id, again.attempt_number) == (claim_.job_id, 2)


def test_an_exhausted_retry_budget_dead_letters(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, max_attempts=1)
    with open_worker(settings) as ctx:
        claim_ = claim(ctx)
        assert claim_ is not None
        assert finish_attempt(ctx.sessions, claim_, RETRY)

    job = job_row(database, job_id)
    assert (job.status, job.completed_at is not None) == ("DEAD_LETTER", True)
    assert attempts_of(database, job_id)[0].outcome == "RETRYABLE_ERROR"
    assert events_of(database, job_id)[-1].details["reason"] == "retries_exhausted"


@pytest.mark.parametrize("wrong", ["worker_id", "lease_token", "attempt_id"])
def test_a_claim_with_the_wrong_identity_changes_nothing(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session], wrong: str
) -> None:
    claim_, sessions = claimed
    impostor = dataclasses.replace(claim_, **{wrong: uuid.uuid4()})

    assert finish_attempt(sessions, impostor, SUCCESS) is False
    if wrong != "attempt_id":  # Ownership is worker plus lease token; renewal ignores the attempt.
        assert renew_lease(sessions, impostor, 30) is False

    assert_untouched(database, claim_)


def test_an_expired_lease_cannot_be_finalized_or_renewed(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed
    set_job(
        database, claim_.job_id, lease_expires_at=database_time(database) - timedelta(seconds=1)
    )
    expired = job_row(database, claim_.job_id).lease_expires_at

    assert finish_attempt(sessions, claim_, SUCCESS) is False
    assert renew_lease(sessions, claim_, 30) is False

    assert_untouched(database, claim_)
    assert job_row(database, claim_.job_id).lease_expires_at == expired


def test_an_expired_deadline_cannot_be_finalized_or_renewed(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed
    past = database_time(database) - timedelta(seconds=1)
    set_job(database, claim_.job_id, lease_expires_at=past, attempt_deadline_at=past)

    assert finish_attempt(sessions, claim_, SUCCESS) is False
    assert renew_lease(sessions, claim_, 30) is False

    assert_untouched(database, claim_)


def test_renewal_extends_the_lease_and_heartbeat_but_never_past_the_deadline(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session]
) -> None:
    claim_, sessions = claimed
    before = job_row(database, claim_.job_id).lease_expires_at

    assert renew_lease(sessions, claim_, 20)

    job = job_row(database, claim_.job_id)
    assert job.lease_expires_at > before
    assert job.lease_expires_at <= job.attempt_deadline_at
    with database() as session:
        beat = session.scalars(
            select(Worker.last_heartbeat_at).where(Worker.id == claim_.worker_id)
        ).one()
    assert beat >= job.updated_at - timedelta(seconds=1)

    # With the deadline closer than a full lease, the lease stops at the deadline.
    deadline = database_time(database) + timedelta(seconds=5)
    set_job(
        database,
        claim_.job_id,
        attempt_deadline_at=deadline,
        lease_expires_at=database_time(database) + timedelta(seconds=2),
    )
    assert renew_lease(sessions, claim_, 20)
    assert job_row(database, claim_.job_id).lease_expires_at == deadline
    assert job_row(database, claim_.job_id).attempt_deadline_at == deadline  # Never extended.


def test_finalization_failure_rolls_back_the_whole_transaction(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session], engine: Engine
) -> None:
    claim_, sessions = claimed
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE FUNCTION refuse_result() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'refused'; END $$"
        )
        connection.exec_driver_sql(
            "CREATE TRIGGER refuse_result BEFORE INSERT ON job_events "
            "FOR EACH ROW WHEN (NEW.event_type = 'SUCCEEDED') EXECUTE FUNCTION refuse_result()"
        )
    try:
        with pytest.raises(DBAPIError):  # Definite failure, not an unknown outcome.
            finish_attempt(sessions, claim_, SUCCESS)
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP FUNCTION refuse_result() CASCADE")

    assert_untouched(database, claim_)


def test_an_unacknowledged_finalizing_commit_is_reported_not_retried(
    claimed: tuple[ClaimedAttempt, Any],
    database: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim_, sessions = claimed
    real_commit = Session.commit

    def commit_then_lose_the_connection(session: Session) -> None:
        real_commit(session)
        raise OperationalError("COMMIT", None, Exception("connection lost"))

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", commit_then_lose_the_connection)
        with pytest.raises(FinalizationOutcomeUnknown):
            finish_attempt(sessions, claim_, SUCCESS)

    assert job_row(database, claim_.job_id).status == "SUCCEEDED"
    assert finish_attempt(sessions, claim_, SUCCESS) is False  # A second attempt changes nothing.
    assert len(events_of(database, claim_.job_id)) == 2


@pytest.mark.parametrize("operation", ["finalize", "renew"])
def test_a_lease_that_expires_while_waiting_for_the_row_lock_is_not_honoured(
    claimed: tuple[ClaimedAttempt, Any],
    database: sessionmaker[Session],
    engine: Engine,
    operation: str,
) -> None:
    claim_, sessions = claimed  # The lease is 1 s long.
    run = (
        (lambda: finish_attempt(sessions, claim_, SUCCESS))
        if operation == "finalize"
        else (lambda: renew_lease(sessions, claim_, 30))
    )
    with engine.connect() as holder, ThreadPoolExecutor(1) as pool:
        holder.execute(select(Job.id).where(Job.id == claim_.job_id).with_for_update())
        waiting = pool.submit(run)
        wait_until_blocked(engine)  # Started while the lease was still valid.
        time.sleep(1.2)  # Now it has expired, though the lock is not yet released.
        holder.rollback()

        assert waiting.result(timeout=30) is False

    assert_untouched(database, claim_)
    assert job_row(database, claim_.job_id).lease_expires_at <= database_time(database)


def test_concurrent_finalizations_apply_exactly_once(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session], settings: Settings
) -> None:
    claim_, _ = claimed
    contexts = [open_worker(settings, f"f{n}") for n in range(6)]
    barrier = threading.Barrier(6)

    def finish(ctx_manager: Any) -> bool:
        with ctx_manager as ctx:
            barrier.wait(timeout=30)
            return finish_attempt(ctx.sessions, claim_, SUCCESS)

    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(finish, contexts))

    assert sorted(results) == [False] * 5 + [True]
    assert [e.event_type for e in events_of(database, claim_.job_id)] == ["CLAIMED", "SUCCEEDED"]


def lock_attempt_row(engine: Engine, attempt_id: uuid.UUID) -> Any:
    holder = engine.connect()
    holder.execute(select(JobAttempt.id).where(JobAttempt.id == attempt_id).with_for_update())
    return holder


@pytest.mark.parametrize("expiry", ["lease", "deadline"])
def test_ownership_expiring_while_waiting_for_the_attempt_lock_is_not_honoured(
    test_settings: Settings,
    database: sessionmaker[Session],
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    expiry: str,
) -> None:
    """Job lock free and lease valid at the start; the wait is for the attempt lock."""
    if expiry == "deadline":  # A 1 s runtime caps the lease at the deadline: both end together.
        short = dataclasses.replace(TASKS["math.sum"], max_runtime_seconds=1)
        monkeypatch.setitem(TASKS, "math.sum", short)
        settings = fast(test_settings, worker_lease_seconds=30)
    else:
        settings = fast(test_settings, worker_lease_seconds=1, worker_renew_interval_seconds=0.3)
    add_job(database)
    with open_worker(settings) as ctx:
        claim_ = claim(ctx)
        assert claim_ is not None
        assert (claim_.lease_expires_at == claim_.deadline_at) is (expiry == "deadline")
        holder = lock_attempt_row(engine, claim_.attempt_id)
        with holder, ThreadPoolExecutor(1) as pool:
            waiting = pool.submit(finish_attempt, ctx.sessions, claim_, SUCCESS)
            wait_until_blocked(engine)  # Holds the job lock, blocked on the attempt lock.
            time.sleep(1.2)  # Ownership ends during the wait.
            holder.rollback()

            assert waiting.result(timeout=30) is False

    assert_untouched(database, claim_)


@pytest.mark.parametrize("field", ["attempt_number", "worker_id"])
def test_finalization_requires_the_attempt_to_match_the_claim(
    claimed: tuple[ClaimedAttempt, Any], database: sessionmaker[Session], field: str
) -> None:
    claim_, sessions = claimed
    value = 99 if field == "attempt_number" else uuid.uuid4()

    assert finish_attempt(sessions, dataclasses.replace(claim_, **{field: value}), SUCCESS) is False

    assert_untouched(database, claim_)
