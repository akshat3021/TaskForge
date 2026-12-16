"""Worker startup rules and behaviour that needs no PostgreSQL."""

import io
import threading

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.worker import runner
from taskforge.worker.cli import configuration_problem, main, parse_args

UNREACHABLE = "postgresql+psycopg://app:hunter2@127.0.0.1:1/taskforge"


def settings(**overrides: object) -> Settings:
    values = {"environment": "local", "database_url": UNREACHABLE, "enabled_tasks": "math.sum"}
    return Settings(**(values | overrides))


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"environment": "production"}, "local' or 'test"),
        ({"database_url": None}, "DATABASE_URL"),
        ({"enabled_tasks": ""}, "no task types"),
        ({"enabled_tasks": "math.sum,shell.exec"}, "unknown tasks"),
    ],
)
def test_worker_refuses_unsafe_or_incomplete_configuration(
    overrides: dict[str, object], fragment: str
) -> None:
    problem = configuration_problem(settings(**overrides))

    assert problem is not None
    assert fragment in problem


def test_worker_accepts_local_and_test_environments() -> None:
    assert configuration_problem(settings()) is None
    assert configuration_problem(settings(environment="test")) is None


@pytest.mark.parametrize("name", ["", "has space", "a" * 101, "semi;colon"])
def test_worker_names_are_restricted(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--name", name])


def test_once_and_exit_when_idle_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--once", "--exit-when-idle"])


def test_main_exits_without_connecting_when_configuration_is_unsafe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TASKFORGE_ENVIRONMENT", "production")
    monkeypatch.setenv("TASKFORGE_DATABASE_URL", UNREACHABLE)
    monkeypatch.setenv("TASKFORGE_ENABLED_TASKS", "math.sum")

    assert main([]) == 2


def test_main_reports_invalid_settings_without_their_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TASKFORGE_DATABASE_URL", "postgresql+psycopg://u:hunter2@h/db?password=x")

    assert main([]) == 2
    assert "hunter2" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "overrides",
    [
        {"worker_renew_interval_seconds": 30},  # Not below the 30 s lease.
        {"worker_poll_min_seconds": 3, "worker_poll_max_seconds": 2},
        {"worker_lease_seconds": 0},
    ],
)
def test_worker_timing_is_validated(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_startup_backs_off_instead_of_spinning_while_the_database_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    ctx = runner.open_worker(settings(), "outage")
    delays: list[float] = []
    attempts = 0

    def unavailable(*_: object) -> str:
        nonlocal attempts
        attempts += 1
        if attempts > 7:
            pytest.fail("startup ignored the retry or shutdown contract")
        raise OperationalError(None, None, RuntimeError("hunter2"))

    def record_wait(event: threading.Event, seconds: float) -> bool:
        delays.append(seconds)
        if len(delays) == 7:
            event.set()
        return event.is_set()

    monkeypatch.setattr(runner, "current_schema_revision", unavailable)
    monkeypatch.setattr(runner, "sleep_unless", record_wait)
    try:
        assert runner.start(ctx) is False
        assert delays == [1, 2, 4, 8, 16, 30, 30]
        assert attempts == len(delays)
        assert log.getvalue().count("database unavailable during startup") == attempts
        assert "hunter2" not in log.getvalue()
        assert all(engine.pool.checkedout() == 0 for engine in ctx.engines)
    finally:
        runner.close_worker(ctx)


def test_startup_unavailable_database_stops_and_releases_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    ctx = runner.open_worker(settings(), "outage")
    entered_backoff = threading.Event()
    original_wait = runner.sleep_unless
    result: list[bool] = []

    def observed_wait(event: threading.Event, seconds: float) -> bool:
        entered_backoff.set()
        # Give the test time to request shutdown without racing the next socket attempt.
        return original_wait(event, max(seconds, 30))

    monkeypatch.setattr(runner, "sleep_unless", observed_wait)
    thread = threading.Thread(target=lambda: result.append(runner.start(ctx)), daemon=True)
    try:
        thread.start()
        # Wait for a real connection failure, not a fixed number of socket attempts.
        assert entered_backoff.wait(timeout=10)
        ctx.stop.set()
        thread.join(timeout=2)
        assert not thread.is_alive()
        assert result == [False]
        assert log.getvalue().count("database unavailable during startup") == 1
        assert "hunter2" not in log.getvalue()
        assert all(engine.pool.checkedout() == 0 for engine in ctx.engines)
    finally:
        ctx.stop.set()
        thread.join(timeout=10)
        if not thread.is_alive():
            runner.close_worker(ctx)


def test_worker_gets_two_single_connection_pools() -> None:
    ctx = runner.open_worker(settings(), "pools")
    try:
        execution, control = ctx.engines

        assert execution is not control
        assert (execution.pool.size(), control.pool.size()) == (1, 1)
        assert ctx.sessions is not ctx.control_sessions
        assert ctx.task_types == {"math.sum"}
    finally:
        runner.close_worker(ctx)


def test_an_unexpected_failure_of_the_lease_control_thread_cancels_the_handler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.unit.test_handlers import claim_for

    def broken(*_: object) -> bool:
        raise RuntimeError("bug")

    monkeypatch.setattr(runner, "renew_lease", broken)
    ctx = runner.open_worker(settings(worker_renew_interval_seconds=0.1), "control")
    cancel, lost, done = threading.Event(), threading.Event(), threading.Event()
    try:
        thread = threading.Thread(
            target=runner.keep_lease,
            args=(
                ctx,
                claim_for("math.sum", {"values": [1]}),
                cancel,
                lost,
                done,
                threading.Event(),
            ),
        )
        thread.start()
        thread.join(timeout=5)

        assert not thread.is_alive()
        # Without a control thread nobody renews the lease, so the handler must stop.
        assert lost.is_set()
        assert cancel.is_set()
    finally:
        done.set()
        runner.close_worker(ctx)


@pytest.mark.parametrize("value", [0, -1, 121])
def test_control_join_timeout_is_bounded(value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(worker_control_join_timeout_seconds=value)
