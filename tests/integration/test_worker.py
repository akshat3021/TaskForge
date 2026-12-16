"""The worker loop, shutdown and multi-worker behaviour on real PostgreSQL."""

import dataclasses
import hashlib
import io
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.db.models import Job, JobAttempt, JobEvent, Worker
from taskforge.jobs.registry import TASKS
from taskforge.worker import runner
from taskforge.worker.cli import main

from .conftest import ROOT, TEST_URL
from .workers import (
    SUM,
    add_job,
    attempts_of,
    database_time,
    events_of,
    fast,
    idle_in_transaction,
    job_row,
    open_worker,
    set_job,
)

TERMINAL = ("SUCCEEDED", "DEAD_LETTER")


@pytest.fixture
def settings(test_settings: Settings) -> Settings:
    return fast(test_settings, worker_lease_seconds=2, worker_renew_interval_seconds=0.3)


def wait_for(condition: Any, timeout: float = 30) -> None:
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.05)


def in_thread(function: Any) -> threading.Thread:
    errors: list[BaseException] = []

    def target() -> None:
        try:
            function()
        except BaseException as error:  # Surface failures of the thread in the test.
            errors.append(error)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join_and_check = lambda t=30: (
        thread.join(t),
        errors and (_ for _ in ()).throw(errors[0]),
    )  # type: ignore[attr-defined]
    return thread


@pytest.mark.parametrize(
    ("task", "payload", "result"),
    [
        ("math.sum", SUM, {"sum": 100}),
        ("math.sum", {"values": [1.5, 2]}, {"sum": 3.5}),
        ("text.sha256", {"text": "abc"}, {"sha256": hashlib.sha256(b"abc").hexdigest()}),
        ("text.word_count", {"text": "a b  c"}, {"words": 3}),
        ("demo.sleep", {"seconds": 0.1}, {"slept_seconds": 0.1}),
        ("demo.fail_until_attempt", {"succeed_on_attempt": 1}, {"attempt": 1}),
    ],
)
def test_each_task_runs_to_success_with_its_documented_result(
    settings: Settings, database: sessionmaker[Session], task: str, payload: dict, result: dict
) -> None:
    job_id = add_job(database, task, payload=payload)
    with open_worker(settings) as ctx:
        assert runner.process_one(ctx) is True
        assert runner.process_one(ctx) is False  # Nothing else is eligible.

    job = job_row(database, job_id)
    assert (job.status, job.result, job.attempt_count) == ("SUCCEEDED", result, 1)
    assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED", "SUCCEEDED"]
    assert all(e.pool.checkedout() == 0 for e in ctx.engines)


def test_retryable_then_successful_execution_uses_the_real_attempt_number(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, "demo.fail_until_attempt", payload={"succeed_on_attempt": 2})
    with open_worker(settings) as ctx:
        runner.process_one(ctx)
        first = job_row(database, job_id)
        set_job(database, job_id, available_at=database_time(database))
        runner.process_one(ctx)

    assert (first.status, first.attempt_count) == ("RETRY_WAIT", 1)
    job = job_row(database, job_id)
    assert (job.status, job.result, job.last_error) == ("SUCCEEDED", {"attempt": 2}, None)
    assert [a.outcome for a in attempts_of(database, job_id)] == ["RETRYABLE_ERROR", "SUCCEEDED"]
    assert [e.event_type for e in events_of(database, job_id)] == [
        "CLAIMED",
        "RETRY_SCHEDULED",
        "CLAIMED",
        "SUCCEEDED",
    ]


@pytest.mark.parametrize(
    ("task", "payload", "fields", "outcome", "reason"),
    [
        ("demo.permanent_failure", {}, {}, "PERMANENT_ERROR", "permanent_error"),
        ("demo.fail_until_attempt", {"succeed_on_attempt": 9}, {"max_attempts": 1},
         "RETRYABLE_ERROR", "retries_exhausted"),
    ],
)  # fmt: skip
def test_failures_end_in_the_dead_letter_state(
    settings: Settings,
    database: sessionmaker[Session],
    task: str,
    payload: dict,
    fields: dict,
    outcome: str,
    reason: str,
) -> None:
    job_id = add_job(database, task, payload=payload, **fields)
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    job = job_row(database, job_id)
    assert (job.status, job.attempt_count, job.completed_at is not None) == ("DEAD_LETTER", 1, True)
    assert attempts_of(database, job_id)[0].outcome == outcome
    assert events_of(database, job_id)[-1].details["reason"] == reason


def test_invalid_persisted_payload_fails_permanently_without_being_logged(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    log = io.StringIO()
    configure_logging("DEBUG", log)
    job_id = add_job(database, payload={"values": ["SECRET-PAYLOAD"]})  # Bypasses the API checks.
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    job = job_row(database, job_id)
    assert (job.status, job.last_error) == ("DEAD_LETTER", "Stored payload failed validation")
    assert "SECRET-PAYLOAD" not in log.getvalue()


def test_an_oversized_result_fails_permanently_and_leaves_consistent_state(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    huge = dataclasses.replace(TASKS["math.sum"], handler=lambda *_: {"x": "a" * 70_000})
    monkeypatch.setitem(TASKS, "math.sum", huge)
    job_id = add_job(database)
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    job = job_row(database, job_id)
    assert (job.status, job.result, job.worker_id) == ("DEAD_LETTER", None, None)
    assert attempts_of(database, job_id)[0].outcome == "PERMANENT_ERROR"


def test_no_transaction_is_open_while_a_handler_runs(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int] = []
    spy = dataclasses.replace(
        TASKS["math.sum"], handler=lambda *_: seen.append(idle_in_transaction(database)) or {}
    )
    monkeypatch.setitem(TASKS, "math.sum", spy)
    add_job(database)
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    assert seen == [0]  # The claim has committed and nothing holds a lock.


def test_a_handler_longer_than_the_lease_finishes_because_the_control_thread_renews(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, Any]] = []
    real = runner.renew_lease

    def recording(sessions: Any, claim: Any, lease_seconds: int) -> bool:
        calls.append((threading.current_thread().name, sessions))
        return real(sessions, claim, lease_seconds)

    monkeypatch.setattr(runner, "renew_lease", recording)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 3.5})  # Lease is 2 s.
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    assert job_row(database, job_id).status == "SUCCEEDED"
    assert len(calls) >= 5
    assert {name for name, _ in calls} == {"lease-control"}  # Never the execution thread.
    assert all(sessions is ctx.control_sessions for _, sessions in calls)
    assert all(sessions is not ctx.sessions for _, sessions in calls)


def test_losing_ownership_cancels_the_handler_and_discards_its_result(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, "demo.sleep", payload={"seconds": 30})
    with open_worker(settings) as ctx:
        thread = in_thread(lambda: runner.process_one(ctx))
        wait_for(lambda: job_row(database, job_id).status == "RUNNING")
        set_job(database, job_id, lease_expires_at=database_time(database) - timedelta(seconds=1))
        started = time.monotonic()
        thread.join_and_check(20)

        assert not thread.is_alive()
        assert time.monotonic() - started < 10  # Cancelled well before the 30 s sleep ended.

    job = job_row(database, job_id)  # Abandoned: only Phase 2C recovery will resolve it.
    assert job.status == "RUNNING"
    assert attempts_of(database, job_id)[0].finished_at is None
    assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED"]


def test_shutdown_drains_the_running_job_and_claims_nothing_more(
    settings: Settings, database: sessionmaker[Session], engine: Engine
) -> None:
    running = add_job(database, "demo.sleep", payload={"seconds": 2}, priority=9)
    waiting = add_job(database, priority=1)
    with open_worker(settings) as ctx:
        thread = in_thread(lambda: runner.run_loop(ctx))
        wait_for(lambda: job_row(database, running).status == "RUNNING")
        ctx.stop.set()

        def worker_state() -> str:
            with database() as session:
                return session.scalars(select(Worker.shutdown_state)).one()

        wait_for(lambda: worker_state() == "DRAINING", timeout=5)  # While still running.
        assert job_row(database, running).status == "RUNNING"
        thread.join_and_check(30)
        assert not thread.is_alive()
        runner.shutdown(ctx)

        assert worker_state() == "STOPPED"

    assert job_row(database, running).status == "SUCCEEDED"
    assert job_row(database, waiting).status == "QUEUED"


def test_a_second_stop_request_cancels_the_handler_and_schedules_a_retry(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    job_id = add_job(database, "demo.sleep", payload={"seconds": 30})
    with open_worker(settings) as ctx:
        thread = in_thread(lambda: runner.run_loop(ctx))
        wait_for(lambda: job_row(database, job_id).status == "RUNNING")
        ctx.stop.set()
        ctx.force_cancel.set()
        thread.join_and_check(20)
        assert not thread.is_alive()

    job = job_row(database, job_id)
    assert (job.status, job.last_error) == ("RETRY_WAIT", "Cancelled by worker shutdown")
    assert attempts_of(database, job_id)[0].outcome == "RETRYABLE_ERROR"


def test_every_process_start_registers_a_new_active_worker(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    with open_worker(settings, "same-name") as first, open_worker(settings, "same-name") as second:
        pass  # Neither is shut down cleanly, as after a crash.

    assert first.id != second.id
    with database() as session:
        rows = session.execute(select(Worker.name, Worker.shutdown_state)).all()
    assert sorted(rows) == [("same-name", "ACTIVE")] * 2


def test_four_workers_drain_a_mixed_queue_without_double_ownership(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    expected: dict[Any, Any] = {}

    def submit(task: str, payload: dict, result: tuple) -> None:
        expected[add_job(database, task, payload=payload)] = result

    for n in range(60):
        submit("math.sum", {"values": [n, n + 1]}, ("SUCCEEDED", 1, {"sum": 2 * n + 1}))
    for n in range(15):
        digest = hashlib.sha256(f"t{n}".encode()).hexdigest()
        submit("text.sha256", {"text": f"t{n}"}, ("SUCCEEDED", 1, {"sha256": digest}))
    for n in range(10):
        submit("text.word_count", {"text": "w " * n}, ("SUCCEEDED", 1, {"words": n}))
    for _ in range(10):
        retry = {"succeed_on_attempt": 2}
        submit("demo.fail_until_attempt", retry, ("SUCCEEDED", 2, {"attempt": 2}))
    for _ in range(5):
        submit("demo.permanent_failure", {}, ("DEAD_LETTER", 1, None))

    guard, active, violations = threading.Lock(), set(), []
    real_claim, real_finish = runner.claim_next_job, runner.finish_attempt

    def tracked_claim(*args: Any) -> Any:
        claimed = real_claim(*args)
        if claimed is not None:
            with guard:
                if claimed.job_id in active:
                    violations.append(claimed.job_id)  # Two owners at once.
                active.add(claimed.job_id)
        return claimed

    def tracked_finish(sessions: Any, claim: Any, outcome: Any) -> bool:
        with guard:
            active.discard(claim.job_id)  # Released just before the outcome is recorded.
        return real_finish(sessions, claim, outcome)

    monkeypatch.setattr(runner, "claim_next_job", tracked_claim)
    monkeypatch.setattr(runner, "finish_attempt", tracked_finish)

    contexts = [runner.open_worker(settings, f"w{n}") for n in range(4)]
    try:
        assert all(runner.start(ctx) for ctx in contexts)
        threads = [in_thread(lambda ctx=ctx: runner.run_loop(ctx)) for ctx in contexts]

        def unfinished() -> int:
            with database() as session:
                query = select(func.count()).select_from(Job).where(Job.status.not_in(TERMINAL))
                return session.scalar(query)

        wait_for(lambda: unfinished() == 0, timeout=90)
    finally:
        for ctx in contexts:
            ctx.stop.set()
        for thread in threads:
            thread.join_and_check(30)
        for ctx in contexts:
            runner.close_worker(ctx)

    assert violations == []
    with database() as session:
        jobs = {job.id: job for job in session.scalars(select(Job))}
        attempts = session.scalars(select(JobAttempt)).all()
        events = session.scalars(select(JobEvent)).all()
    assert {id_: (j.status, j.attempt_count, j.result) for id_, j in jobs.items()} == expected
    assert all(j.worker_id is None and j.lease_token is None for j in jobs.values())
    assert len(attempts) == sum(count for _, count, _ in expected.values())
    assert all(a.finished_at is not None for a in attempts)  # No open attempt left.
    assert len({(a.job_id, a.attempt_number) for a in attempts}) == len(attempts)
    assert len({a.worker_id for a in attempts}) >= 2  # The work really was shared.
    assert sum(e.event_type == "CLAIMED" for e in events) == len(attempts)


def worker_env(settings_env: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("TASKFORGE_")}
    env |= {
        "TASKFORGE_DATABASE_URL": TEST_URL or "",
        "TASKFORGE_ENVIRONMENT": "test",
        "TASKFORGE_ENABLED_TASKS": ",".join(TASKS),
        "TASKFORGE_WORKER_POLL_MIN_SECONDS": "0.1",
        "TASKFORGE_WORKER_POLL_MAX_SECONDS": "0.2",
    }
    return env | (settings_env or {})


def launch(
    command: list[str], registry: list[subprocess.Popen[str]], env: dict[str, str] | None = None
) -> subprocess.Popen[str]:
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env or worker_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    registry.append(process)
    return process


def kill_leftovers(registry: list[subprocess.Popen[str]]) -> None:
    """Kill and reap every process still running, closing its pipes."""
    for process in registry:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=30)


@pytest.fixture
def spawn() -> Iterator[Any]:
    """Start worker processes; any still running when the test ends or times out is killed."""
    started: list[subprocess.Popen[str]] = []

    def start(*args: str, env: dict[str, str] | None = None) -> subprocess.Popen[str]:
        return launch([sys.executable, "-m", "taskforge.worker", *args], started, env)

    yield start
    kill_leftovers(started)


def test_leftover_child_processes_are_killed_when_a_test_ends() -> None:
    registry: list[subprocess.Popen[str]] = []
    forever = [sys.executable, "-c", "import time; time.sleep(600)"]
    process = launch(forever, registry)
    assert process.poll() is None

    kill_leftovers(registry)

    assert process.poll() is not None


def test_two_separate_worker_processes_share_a_queue(
    database: sessionmaker[Session], spawn: Any
) -> None:
    ids = [add_job(database, "demo.sleep", payload={"seconds": 0.4}) for _ in range(24)]

    processes = [spawn("--name", f"proc-{n}", "--exit-when-idle") for n in (1, 2)]
    outputs = [process.communicate(timeout=120)[0] for process in processes]

    assert [process.returncode for process in processes] == [0, 0], outputs
    with database() as session:
        jobs = session.scalars(select(Job)).all()
        attempts = session.scalars(select(JobAttempt)).all()
        workers = session.execute(select(Worker.name, Worker.shutdown_state)).all()
    assert {job.id for job in jobs} == set(ids)
    assert all((j.status, j.attempt_count) == ("SUCCEEDED", 1) for j in jobs)
    assert all(a.finished_at is not None and a.attempt_number == 1 for a in attempts)
    assert len(attempts) == 24
    assert sorted(workers) == [("proc-1", "STOPPED"), ("proc-2", "STOPPED")]
    assert len({a.worker_id for a in attempts}) == 2
    assert all("hunter2" not in text and "seconds" not in text for text in outputs)


def test_once_runs_a_single_cycle_and_a_worker_needs_no_api(
    database: sessionmaker[Session], spawn: Any
) -> None:
    first = add_job(database)
    second = add_job(database)

    process = spawn("--name", "single", "--once")
    output = process.communicate(timeout=60)[0]

    assert process.returncode == 0, output
    statuses = sorted(job_row(database, job_id).status for job_id in (first, second))
    assert statuses == ["QUEUED", "SUCCEEDED"]
    probe = "import sys, taskforge.worker.runner; print('fastapi' in sys.modules)"
    check = subprocess.run(
        [sys.executable, "-c", probe], cwd=ROOT, capture_output=True, text=True, env=worker_env()
    )
    assert check.stdout.strip() == "False"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signal delivery")
def test_sigterm_drains_the_current_job_and_exits_cleanly(
    database: sessionmaker[Session], spawn: Any
) -> None:
    running = add_job(database, "demo.sleep", payload={"seconds": 2}, priority=9)
    waiting = add_job(database, priority=1)
    process = spawn("--name", "signalled")

    wait_for(lambda: job_row(database, running).status == "RUNNING", timeout=60)
    process.send_signal(signal.SIGTERM)
    output = process.communicate(timeout=60)[0]

    assert process.returncode == 0, output
    assert job_row(database, running).status == "SUCCEEDED"
    assert job_row(database, waiting).status == "QUEUED"
    with database() as session:
        assert session.scalars(select(Worker.shutdown_state)).one() == "STOPPED"


def test_a_full_job_logs_progress_at_info_level_without_payload_or_result(
    settings: Settings, database: sessionmaker[Session]
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    payload = {"text": "PAYLOAD-MARKER"}
    add_job(database, "text.sha256", payload=payload)
    with open_worker(settings, "logged") as ctx:
        runner.process_one(ctx)

    output = log.getvalue()
    for message in ("worker registered", "attempt started", "attempt finished"):
        assert message in output
    assert "PAYLOAD-MARKER" not in output
    assert hashlib.sha256(b"PAYLOAD-MARKER").hexdigest() not in output


def control_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "lease-control" and t.is_alive()]


def stall_renewals(monkeypatch: pytest.MonkeyPatch, holding: Any = None) -> tuple[Any, Any]:
    """Make the control thread's renewal hang until `release` is set.

    With `holding`, it first locks the job row through a control session, as a real
    stalled transaction would.
    """
    entered, release = threading.Event(), threading.Event()

    def stalled(sessions: Any, claim: Any, lease_seconds: int) -> bool:
        entered.set()
        if holding:
            with sessions() as session:
                session.execute(select(Job.id).where(Job.id == claim.job_id).with_for_update())
                release.wait(60)
        else:
            release.wait(60)
        return True

    monkeypatch.setattr(runner, "renew_lease", stalled)
    return entered, release


def stall_settings(settings: Settings, **overrides: Any) -> Settings:
    return settings.model_copy(
        update={
            "worker_control_join_timeout_seconds": 0.5,
            "worker_renew_interval_seconds": 0.1,
        }
        | overrides
    )


def test_a_stalled_control_thread_stops_the_worker_before_it_claims_anything_else(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    entered, release = stall_renewals(monkeypatch)
    first = add_job(database, "demo.sleep", payload={"seconds": 0.6}, priority=9)
    second = add_job(database, priority=1)
    with open_worker(stall_settings(settings)) as ctx:
        try:
            with pytest.raises(runner.ControlThreadStalled):
                runner.run_loop(ctx)
            assert entered.is_set()
        finally:
            release.set()
            wait_for(lambda: not control_threads(), timeout=5)

    assert job_row(database, first).status == "SUCCEEDED"  # Guarded finalization is still safe.
    assert job_row(database, second).status == "QUEUED"  # Never claimed.
    wait_for(lambda: not control_threads(), timeout=5)  # The stall ended; nothing leaked.


def test_a_stall_that_blocks_finalization_leaves_the_job_abandoned_not_misrecorded(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, release = stall_renewals(monkeypatch, holding=True)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 0.6})
    with open_worker(stall_settings(settings, db_lock_timeout_ms=200)) as ctx:
        try:
            with pytest.raises(runner.ControlThreadStalled):
                runner.process_one(ctx)
        finally:
            release.set()
            # Let the stalled session close before its pool is disposed.
            wait_for(lambda: not control_threads(), timeout=5)

    job = job_row(database, job_id)  # The result was discarded; Phase 2C will recover the job.
    assert (job.status, job.result) == ("RUNNING", None)
    assert attempts_of(database, job_id)[0].finished_at is None
    assert [e.event_type for e in events_of(database, job_id)] == ["CLAIMED"]
    wait_for(lambda: not control_threads(), timeout=5)


def test_a_stalled_worker_exits_nonzero_and_is_not_recorded_as_stopped(
    database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, release = stall_renewals(monkeypatch)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 0.6})
    for name, value in {
        "TASKFORGE_DATABASE_URL": TEST_URL,
        "TASKFORGE_ENVIRONMENT": "test",
        "TASKFORGE_ENABLED_TASKS": "demo.sleep",
        "TASKFORGE_WORKER_CONTROL_JOIN_TIMEOUT_SECONDS": "0.5",
        "TASKFORGE_WORKER_RENEW_INTERVAL_SECONDS": "0.1",
    }.items():
        monkeypatch.setenv(name, value)
    saved = {n: signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM)}
    try:
        exit_code = main(["--name", "stalled", "--exit-when-idle"])
    finally:
        release.set()
        for number, handler in saved.items():
            signal.signal(number, handler)

    assert exit_code == 1
    with database() as session:
        assert session.scalars(select(Worker.shutdown_state)).one() == "ACTIVE"
    assert job_row(database, job_id).status == "SUCCEEDED"


def test_renewal_continues_while_the_outcome_is_recorded_without_false_loss_reports(
    settings: Settings, database: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    real_renew, real_finish = runner.renew_lease, runner.finish_attempt
    renewals: list[bool] = []
    finalizing = threading.Event()

    def counting_renew(*args: Any) -> bool:
        accepted = real_renew(*args)
        renewals.append(accepted)
        return accepted

    def slow_finish(sessions: Any, claim: Any, outcome: Any) -> bool:
        finalizing.set()
        before = len(renewals)
        wait_for(lambda: len(renewals) > before, timeout=10)  # A renewal while finalizing.
        recorded = real_finish(sessions, claim, outcome)
        before = len(renewals)
        wait_for(lambda: len(renewals) > before, timeout=10)  # One after the commit.
        return recorded

    monkeypatch.setattr(runner, "renew_lease", counting_renew)
    monkeypatch.setattr(runner, "finish_attempt", slow_finish)
    job_id = add_job(database, "demo.sleep", payload={"seconds": 0.5})
    with open_worker(settings) as ctx:
        runner.process_one(ctx)

    assert job_row(database, job_id).status == "SUCCEEDED"
    assert renewals[-1] is False  # Rejected because the job was already finished...
    assert "lease lost" not in log.getvalue()  # ...which is not reported as a loss.
    assert "ownership lost" not in log.getvalue()


@pytest.mark.parametrize("abnormal", [False, True])
def test_the_control_thread_and_connections_are_released_after_every_attempt(
    settings: Settings,
    database: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    abnormal: bool,
) -> None:
    def failing(*_: object) -> None:
        raise RuntimeError("bug in the worker")

    if abnormal:
        monkeypatch.setattr(runner, "run_handler", failing)
    add_job(database)
    with open_worker(settings) as ctx:
        if abnormal:
            with pytest.raises(RuntimeError):
                runner.process_one(ctx)
        else:
            assert runner.process_one(ctx) is True

        assert control_threads() == []
        assert all(engine.pool.checkedout() == 0 for engine in ctx.engines)
