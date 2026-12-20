"""Expired-lease recovery against a real disposable PostgreSQL database."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.models import Job, JobAttempt, JobEvent, Worker
from taskforge.jobs import recovery
from taskforge.jobs.execution import Outcome, finish_attempt, renew_lease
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
    set_job,
)


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    return fast(test_settings)


def expire(database: sessionmaker[Session], job_id: uuid.UUID) -> None:
    set_job(database, job_id, lease_expires_at=database_time(database) - timedelta(seconds=1))


def test_recovery_retries_and_fences_the_old_owner(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database)
    with open_worker(settings, "old") as old, open_worker(settings, "new") as new:
        first = claim(old)
        assert first is not None
        expire(database, job_id)
        assert recovery.recover_expired_jobs(database, 10) == 1
        assert recovery.recover_expired_jobs(database, 10) == 0
        job = job_row(database, job_id)
        [attempt] = attempts_of(database, job_id)
        assert (job.status, job.attempt_count, job.completed_at) == ("RETRY_WAIT", 1, None)
        assert (job.worker_id, job.lease_token, job.lease_expires_at, job.attempt_deadline_at) == (
            None,
            None,
            None,
            None,
        )
        assert attempt.outcome == "LEASE_EXPIRED"
        assert attempt.finished_at == job.updated_at
        assert 1 <= (job.available_at - job.updated_at).total_seconds() <= 2
        set_job(database, job_id, available_at=database_time(database) - timedelta(seconds=1))
        second = claim(new)
        assert second is not None
        assert second.attempt_number == 2
        assert first.lease_token != second.lease_token
        assert not renew_lease(old.sessions, first, 30)
        assert not finish_attempt(old.sessions, first, Outcome("succeeded", {"sum": 999}))
        assert finish_attempt(new.sessions, second, Outcome("succeeded", {"sum": 100}))

    assert job_row(database, job_id).result == {"sum": 100}
    assert [a.outcome for a in attempts_of(database, job_id)] == ["LEASE_EXPIRED", "SUCCEEDED"]
    assert [e.event_type for e in events_of(database, job_id)] == [
        "CLAIMED",
        "RETRY_SCHEDULED",
        "CLAIMED",
        "SUCCEEDED",
    ]


@pytest.mark.parametrize("deadline", [False, True])
def test_exhausted_attempt_is_dead_lettered(
    settings: Settings, database: sessionmaker[Session], deadline: bool
) -> None:
    job_id = add_job(database, max_attempts=1)
    with open_worker(settings) as ctx:
        first = claim(ctx)
        assert first is not None
    if deadline:
        # Keep both deadline records consistent while moving them into the past.
        now = database_time(database)
        past = now - timedelta(seconds=5)
        with database.begin() as session:
            session.execute(
                update(JobAttempt)
                .where(JobAttempt.id == first.attempt_id)
                .values(started_at=past - timedelta(seconds=60), deadline_at=past)
            )
            session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(lease_expires_at=past, attempt_deadline_at=past)
            )
    else:
        expire(database, job_id)
    assert recovery.recover_expired_jobs(database, 10) == 1
    job = job_row(database, job_id)
    [attempt] = attempts_of(database, job_id)
    assert (job.status, job.attempt_count) == ("DEAD_LETTER", 1)
    assert job.completed_at == attempt.finished_at
    assert attempt.outcome == ("DEADLINE_EXCEEDED" if deadline else "LEASE_EXPIRED")
    assert events_of(database, job_id)[-1].event_type == "DEAD_LETTERED"
    assert recovery.recover_expired_jobs(database, 10) == 0


def test_online_expired_is_recovered_but_offline_valid_is_not(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    a, b = add_job(database), add_job(database)
    with open_worker(settings, "online") as online, open_worker(settings, "offline") as offline:
        first, second = claim(online), claim(offline)
        assert first is not None and second is not None
        expire(database, first.job_id)
        stale = database_time(database) - timedelta(hours=1)
        with database.begin() as session:
            session.execute(
                update(Worker).where(Worker.id == offline.id).values(last_heartbeat_at=stale)
            )
        assert recovery.recover_expired_jobs(database, 10) == 1
        assert job_row(database, first.job_id).status == "RETRY_WAIT"
        assert job_row(database, second.job_id).status == "RUNNING"
        assert attempts_of(database, second.job_id)[0].finished_at is None
        assert {first.job_id, second.job_id} == {a, b}


def test_batch_limit_and_concurrent_recoverers(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    ids = [add_job(database, max_attempts=1) for _ in range(6)]
    with open_worker(settings) as ctx:
        for _ in ids:
            assert claim(ctx) is not None
    for job_id in ids:
        expire(database, job_id)
    assert recovery.recover_expired_jobs(database, 2) == 2
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(pool.map(lambda _: recovery.recover_expired_jobs(database, 10), range(2)))
    assert sum(counts) == 4
    assert recovery.recover_expired_jobs(database, 10) == 0
    for job_id in ids:
        assert job_row(database, job_id).status == "DEAD_LETTER"
        assert [a.outcome for a in attempts_of(database, job_id)] == ["LEASE_EXPIRED"]
        assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED", "DEAD_LETTERED"]


def test_locked_job_is_skipped_without_blocking_other_recovery(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    for _ in range(2):
        add_job(database)
    with open_worker(settings) as ctx:
        first, second = claim(ctx), claim(ctx)
        assert first is not None and second is not None
    expire(database, first.job_id)
    expire(database, second.job_id)
    with database.begin() as lock:
        lock.execute(select(Job.id).where(Job.id == first.job_id).with_for_update())
        assert recovery.recover_expired_jobs(database, 10) == 1
        assert job_row(database, first.job_id).status == "RUNNING"
        assert job_row(database, second.job_id).status == "RETRY_WAIT"
    assert recovery.recover_expired_jobs(database, 10) == 1


def test_missing_open_attempt_does_not_block_other_jobs(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    add_job(database)
    add_job(database)
    with open_worker(settings) as ctx:
        first, second = claim(ctx), claim(ctx)
        assert first is not None and second is not None
    now = database_time(database)
    with database.begin() as session:
        # Deliberately inconsistent history, allowed by the schema.
        attempt = session.get_one(JobAttempt, first.attempt_id)
        attempt.finished_at = now
        attempt.outcome = "LEASE_EXPIRED"
        attempt.duration_ms = 0
    expire(database, first.job_id)
    expire(database, second.job_id)
    assert recovery.recover_expired_jobs(database, 10) == 1
    assert job_row(database, first.job_id).status == "RUNNING"
    assert job_row(database, second.job_id).status == "RETRY_WAIT"


def test_regular_loop_recovers_on_startup(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, max_attempts=1)
    with open_worker(settings) as old:
        assert claim(old) is not None
    expire(database, job_id)
    with open_worker(settings) as new:
        runner.run_loop(new, exit_when_idle=True)
    assert job_row(database, job_id).status == "DEAD_LETTER"


def test_recovery_event_failure_rolls_back_attempt_and_job(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    job_id = add_job(database)
    with open_worker(settings) as ctx:
        assert claim(ctx) is not None
    expire(database, job_id)
    before = job_row(database, job_id)
    monkeypatch.setattr(recovery, "JobEvent", lambda **kw: JobEvent(**(kw | {"event_type": ""})))
    with pytest.raises(IntegrityError):
        recovery.recover_expired_jobs(database, 10)
    after = job_row(database, job_id)
    assert (after.status, after.lease_token) == ("RUNNING", before.lease_token)
    assert attempts_of(database, job_id)[0].finished_at is None
    assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED"]
