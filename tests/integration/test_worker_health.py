"""Heartbeats, derived health, the monitoring API and supervision on real PostgreSQL."""

import dataclasses
import io
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.engine import create_database_engine
from taskforge.db.models import Job
from taskforge.jobs.execution import (
    FinalizationOutcomeUnknown,
    ownership_state,
    record_heartbeat,
)
from taskforge.jobs.registry import TASKS
from taskforge.jobs.workers import list_workers
from taskforge.main import create_app
from taskforge.worker import runner

from ..client import get
from . import factories
from .workers import (
    Background,
    add_job,
    add_worker,
    attempts_of,
    claim,
    control_threads,
    database_time,
    events_of,
    fast,
    job_row,
    open_worker,
    set_job,
    wait_for,
    worker_row,
)

AT = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
THRESHOLD = 15.0


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    return fast(
        test_settings,
        worker_lease_seconds=2,
        worker_renew_interval_seconds=0.3,
        worker_heartbeat_interval_seconds=0.2,
    )


def heartbeats_seen(database: sessionmaker[Session], worker_id: uuid.UUID, count: int) -> bool:
    """Whether the worker's heartbeat has taken `count` distinct new values (tracked per call)."""
    seen = heartbeats_seen.__dict__.setdefault("values", {}).setdefault(worker_id, set())
    seen.add(worker_row(database, worker_id).last_heartbeat_at)
    return len(seen) > count


@pytest.fixture(autouse=True)
def _reset_heartbeat_tracking() -> Iterator[None]:
    heartbeats_seen.__dict__.pop("values", None)
    yield


# --- Heartbeats on real workers -------------------------------------------------------------


def test_an_idle_worker_keeps_heartbeating(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    with open_worker(settings) as ctx:
        loop = Background(lambda: runner.run_loop(ctx))
        try:
            wait_for(lambda: heartbeats_seen(database, ctx.id, 3))  # Registration + 3 more.
        finally:
            ctx.stop.set()
            loop.join()


def test_a_busy_worker_keeps_heartbeating_while_its_handler_runs(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, "demo.sleep", payload={"seconds": 3})
    with open_worker(settings) as ctx:
        attempt = Background(lambda: runner.process_one(ctx))
        wait_for(lambda: job_row(database, job_id).status == "RUNNING")
        wait_for(lambda: heartbeats_seen(database, ctx.id, 3))

        assert job_row(database, job_id).status == "RUNNING"  # Still executing.
        attempt.join()


def test_heartbeats_continue_while_draining_until_the_worker_stops(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, "demo.sleep", payload={"seconds": 3})
    with open_worker(settings) as ctx:
        loop = Background(lambda: runner.run_loop(ctx))
        wait_for(lambda: job_row(database, job_id).status == "RUNNING")
        ctx.stop.set()
        wait_for(lambda: worker_row(database, ctx.id).shutdown_state == "DRAINING")
        draining_beat = worker_row(database, ctx.id).last_heartbeat_at

        wait_for(lambda: worker_row(database, ctx.id).last_heartbeat_at > draining_beat)
        assert job_row(database, job_id).status == "RUNNING"  # The beat happened mid-drain.
        loop.join()
        runner.shutdown(ctx)

    assert worker_row(database, ctx.id).shutdown_state == "STOPPED"
    assert job_row(database, job_id).status == "SUCCEEDED"


def test_a_stopped_worker_is_never_revived_or_touched_by_a_late_heartbeat(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    with open_worker(settings) as ctx:
        runner.shutdown(ctx)
        stopped = worker_row(database, ctx.id)

        assert record_heartbeat(ctx.sessions, ctx.id) is False
        runner.beat(ctx, ctx.control_sessions)  # What a late control thread would do.

    after = worker_row(database, ctx.id)
    assert (after.shutdown_state, after.last_heartbeat_at) == ("STOPPED", stopped.last_heartbeat_at)


def test_one_control_thread_and_two_connections_at_most_ever_exist(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[tuple[int, int, int]] = []

    def spy(*_: object) -> dict[str, Any]:
        execution, control = ctx.engines
        observed.append(
            (len(control_threads()), execution.pool.checkedout(), control.pool.checkedout())
        )
        return {}

    monkeypatch.setitem(TASKS, "math.sum", dataclasses.replace(TASKS["math.sum"], handler=spy))
    for _ in range(4):
        add_job(database)
    with open_worker(settings) as ctx:
        while runner.process_one(ctx):
            assert control_threads() == []  # Joined before the next claim.

    assert len(observed) == 4
    assert all(
        threads == 1 and execution == 0 and control <= 1 for threads, execution, control in observed
    )
    assert all(engine.pool.checkedout() == 0 for engine in ctx.engines)
    assert ctx.engines[0].pool.size() == ctx.engines[1].pool.size() == 1


# --- Derived health with a fixed clock ------------------------------------------------------


def listing(database: sessionmaker[Session], at: datetime | None = AT, **filters: Any) -> Any:
    options: dict[str, Any] = {"shutdown_state": None, "health": None, "limit": 100, "offset": 0}
    with database() as session:
        return list_workers(session, offline_after_seconds=THRESHOLD, at=at, **(options | filters))


@pytest.mark.parametrize(
    ("state", "age_seconds", "expected"),
    [
        ("ACTIVE", 1, "ONLINE"),
        ("DRAINING", 1, "ONLINE"),
        ("ACTIVE", 20, "OFFLINE"),
        ("DRAINING", 20, "OFFLINE"),
        ("STOPPED", 1, "STOPPED"),
        ("STOPPED", 86_400, "STOPPED"),
    ],
)
def test_health_combines_lifecycle_and_heartbeat_age(
    database: sessionmaker[Session], state: str, age_seconds: float, expected: str
) -> None:
    add_worker(database, state, AT - timedelta(seconds=age_seconds))

    [worker] = listing(database).workers

    assert (worker.shutdown_state, worker.health) == (state, expected)  # Lifecycle stays visible.


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (timedelta(seconds=15) - timedelta(microseconds=1), "ONLINE"),
        (timedelta(seconds=15), "OFFLINE"),  # Reaching the threshold is offline.
        (timedelta(seconds=15) + timedelta(microseconds=1), "OFFLINE"),
    ],
)
def test_the_offline_threshold_boundary_is_exact(
    database: sessionmaker[Session], age: timedelta, expected: str
) -> None:
    add_worker(database, "ACTIVE", AT - age)

    assert listing(database).workers[0].health == expected


def test_every_worker_in_a_response_is_judged_at_one_time(database: sessionmaker[Session]) -> None:
    for seconds in (1, 7, 14, 16, 40):
        add_worker(
            database,
            "ACTIVE",
            AT - timedelta(seconds=seconds),
            registered=AT - timedelta(seconds=seconds),
        )

    result = listing(database)

    assert result.evaluated_at == AT
    assert sorted(w.heartbeat_age_seconds for w in result.workers) == [1, 7, 14, 16, 40]
    assert sorted(w.health for w in result.workers) == [
        "OFFLINE",
        "OFFLINE",
        "ONLINE",
        "ONLINE",
        "ONLINE",
    ]


def test_the_database_clock_is_used_when_no_time_is_given(database: sessionmaker[Session]) -> None:
    now = database_time(database)
    add_worker(database, "ACTIVE", now - timedelta(seconds=60))

    result = listing(database, at=None)

    assert result.workers[0].health == "OFFLINE"
    assert now <= result.evaluated_at <= database_time(database)


def test_health_returns_to_online_when_heartbeats_resume(database: sessionmaker[Session]) -> None:
    worker_id = add_worker(database, "ACTIVE", database_time(database) - timedelta(seconds=60))
    assert listing(database, at=None).workers[0].health == "OFFLINE"

    with database() as session:  # Any worker session can resume heartbeating.
        assert record_heartbeat(sessionmaker(session.get_bind()), worker_id) is True

    assert listing(database, at=None).workers[0].health == "ONLINE"


# --- The monitoring API ---------------------------------------------------------------------


@pytest.fixture
def app(settings: Settings, database: sessionmaker[Session]) -> Iterator[FastAPI]:
    app = create_app(settings.model_copy(update={"worker_offline_threshold_seconds": THRESHOLD}))
    try:
        yield app
        assert app.state.engine.pool.checkedout() == 0
    finally:
        app.state.engine.dispose()


def fetch(app: FastAPI, query: str = "") -> httpx.Response:
    return get(app, "/api/v1/workers" + (f"?{query}" if query else ""))


def test_an_empty_system_has_no_workers(app: FastAPI) -> None:
    body = fetch(app).json()

    assert body["items"] == []
    assert (body["limit"], body["offset"], body["has_more"]) == (20, 0, False)
    assert body["offline_after_seconds"] == THRESHOLD
    datetime.fromisoformat(body["evaluated_at"])


def test_workers_are_listed_newest_first_with_a_stable_page_order(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    now = database_time(database)
    ids = sorted(
        (add_worker(database, "ACTIVE", now, registered=now) for _ in range(5)), reverse=True
    )

    def page(query: str) -> tuple[list[str], bool]:
        body = fetch(app, query).json()
        return [w["id"] for w in body["items"]], body["has_more"]

    expected = [str(i) for i in ids]  # Equal timestamps: the ID breaks the tie.
    assert page("limit=2") == (expected[:2], True)
    assert page("limit=2&offset=4") == (expected[4:], False)
    assert page("offset=5") == ([], False)


def test_workers_can_be_filtered_by_lifecycle_and_health(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    now = database_time(database)
    fresh, stale = now, now - timedelta(minutes=5)
    online = add_worker(database, "ACTIVE", fresh)
    draining = add_worker(database, "DRAINING", fresh)
    offline = add_worker(database, "ACTIVE", stale)
    stopped = add_worker(database, "STOPPED", stale)

    def ids(query: str) -> set[str]:
        return {w["id"] for w in fetch(app, query).json()["items"]}

    assert ids("health=ONLINE") == {str(online), str(draining)}
    assert ids("health=OFFLINE") == {str(offline)}
    assert ids("health=STOPPED") == {str(stopped)}
    assert ids("shutdown_state=DRAINING") == {str(draining)}
    assert ids("shutdown_state=ACTIVE&health=OFFLINE") == {str(offline)}
    assert ids("shutdown_state=STOPPED&health=ONLINE") == set()


def running_job(
    database: sessionmaker[Session], worker_id: uuid.UUID, lease: timedelta
) -> uuid.UUID:
    now = database_time(database)
    fields = factories.running(
        worker_id,
        lease_expires_at=now + lease,
        attempt_deadline_at=now + max(lease, timedelta(seconds=1)),
    )
    return add_job(database, **fields)


def test_job_assignment_is_reported_with_its_real_validity_and_nothing_secret(
    app: FastAPI, database: sessionmaker[Session]
) -> None:
    now = database_time(database)
    fresh, stale = now, now - timedelta(minutes=5)
    healthy = add_worker(database, "ACTIVE", fresh, name="healthy")
    idle = add_worker(database, "ACTIVE", fresh, name="idle")
    silent_valid = add_worker(database, "ACTIVE", stale, name="silent-valid")
    silent_expired = add_worker(database, "ACTIVE", stale, name="silent-expired")
    job_ok = running_job(database, healthy, timedelta(seconds=60))
    job_valid = running_job(database, silent_valid, timedelta(seconds=60))
    # An expired lease: the deadline sits at or after it, so the row constraints still hold.
    job_expired = running_job(database, silent_expired, timedelta(seconds=-5))
    token = str(job_row(database, job_ok).lease_token)

    response = fetch(app)
    by_name = {w["name"]: w for w in response.json()["items"]}

    assert (by_name["healthy"]["health"], by_name["healthy"]["current_job_id"]) == (
        "ONLINE",
        str(job_ok),
    )
    assert by_name["healthy"]["current_job_lease_valid"] is True
    assert by_name["idle"]["current_job_id"] is None
    assert by_name["idle"]["current_job_lease_valid"] is None
    # OFFLINE does not mean the lease is gone, and a recorded job does not mean a valid one.
    assert (
        by_name["silent-valid"]["health"],
        by_name["silent-valid"]["current_job_lease_valid"],
    ) == ("OFFLINE", True)
    assert by_name["silent-valid"]["current_job_id"] == str(job_valid)
    assert by_name["silent-expired"]["current_job_id"] == str(job_expired)
    assert by_name["silent-expired"]["current_job_lease_valid"] is False
    assert token not in response.text
    assert not {"lease_token", "payload", "worker_id"} & set(by_name["healthy"])
    assert idle  # Registered but unused.


def test_a_stale_worker_changes_nothing_about_its_job(
    app: FastAPI, database: sessionmaker[Session], settings: Settings
) -> None:
    stale = database_time(database) - timedelta(minutes=5)
    worker_id = add_worker(database, "ACTIVE", stale)
    job_id = running_job(database, worker_id, timedelta(seconds=60))
    before = job_row(database, job_id)

    assert fetch(app).json()["items"][0]["health"] == "OFFLINE"
    with open_worker(settings) as other:  # Another healthy worker cannot take it over either.
        assert claim(other) is None

    after = job_row(database, job_id)
    assert {c.name: getattr(after, c.name) for c in Job.__table__.columns} == {
        c.name: getattr(before, c.name) for c in Job.__table__.columns
    }
    assert after.status == "RUNNING"
    assert attempts_of(database, job_id) == []
    assert events_of(database, job_id) == []


def test_the_running_job_lookup_can_use_the_partial_index(engine: Engine) -> None:
    from sqlalchemy import text

    with engine.connect() as connection:
        connection.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(
            connection.execute(
                text(
                    "EXPLAIN SELECT worker_id, id FROM jobs "
                    "WHERE status = 'RUNNING' AND worker_id = ANY(:ids)"
                ),
                {"ids": [uuid.uuid4()]},
            ).scalars()
        )

    assert "ix_jobs_lease_expiry" in plan  # Only RUNNING rows are read, never the whole table.


# --- Supervision under failure --------------------------------------------------------------


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("finished", "job_finished"),
        ("other_worker", "owner_changed"),
        ("lease", "lease_expired"),
        ("deadline", "deadline_expired"),
    ],
)
def test_rejection_reasons_are_told_apart(
    settings: Settings, database: sessionmaker[Session], setup: str, reason: str
) -> None:
    add_job(database)
    with open_worker(settings) as ctx:
        claim_ = claim(ctx)
        assert claim_ is not None
        past = database_time(database) - timedelta(seconds=1)
        changes: dict[str, Any] = {
            "finished": {
                "status": "SUCCEEDED",
                "completed_at": past,
                "worker_id": None,
                "lease_token": None,
                "lease_expires_at": None,
                "attempt_deadline_at": None,
            },
            "other_worker": {"lease_token": uuid.uuid4()},
            "lease": {"lease_expires_at": past},
            "deadline": {"lease_expires_at": past, "attempt_deadline_at": past},
        }[setup]
        set_job(database, claim_.job_id, **changes)

        assert ownership_state(ctx.control_sessions, claim_) == reason


def test_a_temporary_renewal_failure_does_not_cost_the_attempt_its_ownership(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    real, calls = runner.renew_lease, []

    def flaky(*args: Any) -> bool:
        calls.append(1)
        if len(calls) <= 2:
            raise OperationalError("UPDATE", None, Exception("connection reset"))
        return real(*args)

    monkeypatch.setattr(runner, "renew_lease", flaky)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 1.5})
    with open_worker(settings.model_copy(update={"worker_renew_interval_seconds": 0.2})) as ctx:
        runner.process_one(ctx)

    assert job_row(database, job_id).status == "SUCCEEDED"
    output = log.getvalue()
    assert output.count("lease renewal failed") == 2
    assert "lease rejected" not in output
    assert "lease unconfirmed" not in output


def test_an_outage_longer_than_the_lease_cancels_the_attempt_without_a_tight_retry_loop(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    calls: list[float] = []

    def unavailable(*args: Any) -> bool:
        calls.append(time.monotonic())
        raise OperationalError("UPDATE", None, Exception("down"))

    monkeypatch.setattr(runner, "renew_lease", unavailable)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 30})
    configured = settings.model_copy(
        update={"worker_lease_seconds": 1, "worker_renew_interval_seconds": 0.2}
    )
    with open_worker(configured) as ctx:
        started = time.monotonic()
        runner.process_one(ctx)  # Returns because the handler was cancelled.
        elapsed = time.monotonic() - started

    assert elapsed < 10
    assert "lease unconfirmed" in log.getvalue()
    assert len(calls) <= elapsed / 0.2 + 2  # Paced by the interval.
    job = job_row(database, job_id)  # Abandoned until Phase 2C: the result was not trusted.
    assert (job.status, job.result) == ("RUNNING", None)
    assert attempts_of(database, job_id)[0].finished_at is None
    assert (
        worker_row(database, ctx.id).last_heartbeat_at > worker_row(database, ctx.id).registered_at
    )


def test_an_unknown_finalization_outcome_never_runs_the_handler_again(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    runs, finishes = [], []
    spy = dataclasses.replace(TASKS["math.sum"], handler=lambda *a: runs.append(1) or {"sum": 1})
    monkeypatch.setitem(TASKS, "math.sum", spy)

    def unknown(*args: Any) -> bool:
        finishes.append(1)
        raise FinalizationOutcomeUnknown

    monkeypatch.setattr(runner, "finish_attempt", unknown)
    add_job(database)
    with open_worker(settings) as ctx:
        assert runner.process_one(ctx) is True
        assert runner.process_one(ctx) is False  # The job is RUNNING, not eligible again.

    assert (len(runs), len(finishes)) == (1, 1)


def test_shutdown_during_a_database_outage_does_not_claim_a_clean_stop(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)

    def unavailable(*args: Any) -> None:
        raise OperationalError("UPDATE", None, Exception("hunter2"))

    with open_worker(settings) as ctx:
        monkeypatch.setattr(runner, "set_worker_state", unavailable)
        runner.shutdown(ctx)  # Must not raise.

    assert worker_row(database, ctx.id).shutdown_state == "ACTIVE"
    assert "could not record worker shutdown" in log.getvalue()
    assert "hunter2" not in log.getvalue()


def test_shutdown_stops_claims_and_never_marks_a_stalled_worker_stopped(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    waiting = add_job(database)
    with open_worker(settings) as ctx:
        ctx.stop.set()
        runner.run_loop(ctx)  # Returns at once and claims nothing.

    assert job_row(database, waiting).status == "QUEUED"
    assert worker_row(database, ctx.id).shutdown_state == "ACTIVE"  # Not stopped until recorded.


# --- TF-011: the listing is one coherent observation -----------------------------------------


FINISHED = {
    "status": "SUCCEEDED",
    "completed_at": AT,
    "worker_id": None,
    "lease_token": None,
    "lease_expires_at": None,
    "attempt_deadline_at": None,
}


def between_statements(engine: Engine, actions: dict[str, Any]) -> None:
    """Run `actions[marker]` once, right after the first statement containing `marker`."""
    done: set[str] = set()

    @event.listens_for(engine, "after_cursor_execute")
    def run(connection: Any, cursor: Any, statement: str, *rest: Any) -> None:
        for marker, action in actions.items():
            if marker in statement and marker not in done:
                done.add(marker)
                action()


def test_a_listing_is_one_snapshot_even_while_heartbeats_and_jobs_change(
    settings: Settings, database: sessionmaker[Session], engine: Engine
) -> None:
    now = database_time(database)
    stale = now - timedelta(seconds=20)
    worker_id = add_worker(database, "ACTIVE", stale)
    job_id = running_job(database, worker_id, timedelta(seconds=60))
    reader = create_database_engine(settings)
    other = sessionmaker(engine)
    try:
        between_statements(
            reader,
            {
                # A heartbeat commits after the evaluation time was read...
                "clock_timestamp": lambda: record_heartbeat(other, worker_id),
                # ...and the job finishes after the workers were read.
                "FROM workers": lambda: set_job(database, job_id, **FINISHED),
            },
        )

        with sessionmaker(reader)() as session:
            result = list_workers(
                session, offline_after_seconds=THRESHOLD, shutdown_state=None, health=None,
                limit=20, offset=0,
            )  # fmt: skip
    finally:
        reader.dispose()

    [worker] = result.workers
    assert worker.heartbeat_age_seconds >= 0  # Never a heartbeat from the future.
    assert worker.last_heartbeat_at == stale  # The heartbeat as of the snapshot...
    assert worker.health == "OFFLINE"  # ...so health agrees with it.
    assert worker.current_job_id == job_id  # The job as of the same snapshot,
    assert worker.current_job_lease_valid is True  # not as it is a moment later.
    assert worker_row(database, worker_id).last_heartbeat_at > stale  # The commits did happen.
    assert job_row(database, job_id).status == "SUCCEEDED"


def test_the_listing_transaction_is_read_only_and_leaves_the_pool_unchanged(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    add_worker(database, "ACTIVE", database_time(database))
    reader = create_database_engine(settings.model_copy(update={"db_pool_size": 1}))
    try:
        with sessionmaker(reader)() as session:
            list_workers(
                session, offline_after_seconds=THRESHOLD, shutdown_state=None, health=None,
                limit=20, offset=0,
            )  # fmt: skip
            inside = (
                session.execute(text("SHOW transaction_isolation")).scalar_one(),
                session.execute(text("SHOW transaction_read_only")).scalar_one(),
            )
            with pytest.raises(Exception, match="read-only"):
                session.execute(text("UPDATE workers SET name = name"))
        with reader.connect() as connection:  # The same pooled connection, reused.
            after = (
                connection.execute(text("SHOW transaction_isolation")).scalar_one(),
                connection.execute(text("SHOW transaction_read_only")).scalar_one(),
            )
        assert reader.pool.checkedout() == 0
    finally:
        reader.dispose()

    assert inside == ("repeatable read", "on")
    assert after == ("read committed", "off")  # Execution transactions are unaffected.


@pytest.mark.parametrize(
    ("leases", "chosen"),
    [
        ([60, -5], 0),  # An unexpired assignment beats an expired one.
        ([-5, 60], 1),
        ([30, 90], 1),  # Both valid: the later lease.
        ([-30, -5], 1),  # Both expired: the one that expired most recently.
    ],
)
def test_several_running_assignments_resolve_deterministically(
    database: sessionmaker[Session], leases: list[int], chosen: int
) -> None:
    worker_id = add_worker(database, "ACTIVE", database_time(database))
    jobs = [running_job(database, worker_id, timedelta(seconds=s)) for s in leases]

    [worker] = listing(database, at=None).workers

    assert worker.current_job_id == jobs[chosen]
    assert worker.current_job_lease_valid is (max(leases[chosen], -1) > 0)


def test_equal_assignments_are_ordered_by_job_id(database: sessionmaker[Session]) -> None:
    worker_id = add_worker(database, "ACTIVE", database_time(database))
    lease = database_time(database) + timedelta(seconds=60)
    ids = [
        add_job(
            database,
            **factories.running(worker_id, lease_expires_at=lease, attempt_deadline_at=lease),
        )
        for _ in range(3)
    ]

    assert listing(database, at=None).workers[0].current_job_id == max(ids)
