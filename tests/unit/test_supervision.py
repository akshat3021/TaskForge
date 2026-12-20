"""Heartbeats, lease supervision and backoff, with controlled failures and no PostgreSQL."""

import io
import threading
import time
from itertools import pairwise
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from taskforge.core.config import Settings
from taskforge.core.logging import configure_logging
from taskforge.worker import runner

from .test_handlers import claim_for

UNREACHABLE = "postgresql+psycopg://app:hunter2@127.0.0.1:1/taskforge"


def settings(**overrides: Any) -> Settings:
    values = {
        "environment": "local",
        "database_url": UNREACHABLE,
        "enabled_tasks": "math.sum",
        "worker_lease_seconds": 1,
        "worker_renew_interval_seconds": 0.05,
        "worker_heartbeat_interval_seconds": 0.05,
        "worker_poll_min_seconds": 0.02,
        "worker_poll_max_seconds": 0.05,
    }
    return Settings(**(values | overrides))


def wait_for(condition: Any, timeout: float = 10) -> None:
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


class Control:
    """Run keep_lease on a thread with fake database operations."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        renew: Any,
        set_state: Any = None,
        claimed_at: float | None = None,
        **overrides: Any,
    ) -> None:
        self.beats = 0
        self.renewals = 0
        self.log = io.StringIO()
        configure_logging("INFO", self.log)

        def renewing(*args: Any) -> bool:
            self.renewals += 1
            return renew(self.renewals)

        def beating(*args: Any) -> bool:
            self.beats += 1
            return True

        monkeypatch.setattr(runner, "renew_lease", renewing)
        monkeypatch.setattr(runner, "record_heartbeat", beating)
        monkeypatch.setattr(runner, "ownership_state", lambda *args: "lease_expired")
        monkeypatch.setattr(runner, "set_worker_state", set_state or (lambda *args: None))
        self.ctx = runner.open_worker(settings(**overrides), "supervised")
        self.cancel, self.lost, self.done, self.settling = (threading.Event() for _ in range(4))
        self.thread = threading.Thread(
            target=runner.keep_lease,
            args=(
                self.ctx,
                claim_for("math.sum", {"values": [1]}),
                self.cancel,
                self.lost,
                self.done,
                self.settling,
                claimed_at,
            ),
        )

    def __enter__(self) -> "Control":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.done.set()
        self.thread.join(timeout=5)
        assert not self.thread.is_alive()
        runner.close_worker(self.ctx)


def raise_unavailable(_: int) -> bool:
    raise OperationalError("UPDATE", None, Exception("hunter2 is the password"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"worker_heartbeat_interval_seconds": 8, "worker_offline_threshold_seconds": 15},
        {"worker_offline_threshold_seconds": 5},
        {"worker_poll_max_seconds": 6},  # Idle heartbeats ride on polling.
        {"worker_control_statement_timeout_ms": 20_000},  # Not below the offline threshold.
        {"worker_control_join_timeout_seconds": 3},  # Below the control statement and lock waits.
        {"worker_heartbeat_interval_seconds": 0},
        {"worker_offline_threshold_seconds": 601},
        {"worker_watchdog_grace_seconds": 0},
        {"worker_watchdog_grace_seconds": 11},
    ],
)
def test_contradictory_or_unsafe_timing_is_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Settings(**overrides)


def test_the_documented_defaults_are_coherent() -> None:
    config = Settings()

    assert config.worker_watchdog_grace_seconds == 2
    assert (config.worker_heartbeat_interval_seconds, config.worker_offline_threshold_seconds) == (
        5,
        15,
    )
    assert (config.worker_renew_interval_seconds, config.worker_lease_seconds) == (5, 30)
    assert (config.db_lock_timeout_ms, config.worker_control_statement_timeout_ms) == (2000, 4000)


def test_heartbeats_continue_after_the_lease_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with Control(monkeypatch, renew=lambda n: False) as control:
        wait_for(control.lost.is_set)
        beats = control.beats

        wait_for(lambda: control.beats >= beats + 3)  # The worker is alive, so it still beats.

        assert control.cancel.is_set()
        assert control.renewals == 1  # No renewals once ownership is rejected.
        assert '"reason": "lease_expired"' in control.log.getvalue()


def test_renewal_failures_are_connectivity_not_a_verdict_and_do_not_stop_heartbeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Control(monkeypatch, raise_unavailable, worker_lease_seconds=30) as control:
        wait_for(lambda: control.renewals >= 3)

        assert not control.lost.is_set()  # Ownership is still presumed: 30 s lease.
        assert control.beats >= 2
        output = control.log.getvalue()
        assert output.count("lease renewal failed") >= 3
        assert "hunter2" not in output
        assert "lease rejected" not in output


def test_a_transient_renewal_failure_followed_by_success_keeps_ownership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def flaky(call: int) -> bool:
        if call <= 2:
            raise_unavailable(call)
        return True

    with Control(monkeypatch, flaky, worker_lease_seconds=2) as control:
        wait_for(lambda: control.renewals >= 40)  # Well past the original 2 s lease.

        assert not control.lost.is_set()
        assert not control.cancel.is_set()


def test_ownership_is_not_assumed_when_renewals_keep_failing_past_the_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = time.monotonic()
    with Control(monkeypatch, raise_unavailable, worker_lease_seconds=1) as control:
        wait_for(control.lost.is_set)
        elapsed = time.monotonic() - started
        calls_at_loss = control.renewals

        time.sleep(0.3)

        assert control.cancel.is_set()
        assert "lease unconfirmed" in control.log.getvalue()
        assert (
            control.renewals == calls_at_loss
        )  # No further renewals once ownership is unconfirmed.
        assert calls_at_loss <= elapsed / 0.05 + 2  # Paced by the interval, not a tight loop.
        assert control.beats >= 1


def test_a_rejection_after_settling_is_not_reported_as_a_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with Control(monkeypatch, renew=lambda n: False) as control:
        control.settling.set()  # The outcome is being (or was) recorded.
        wait_for(lambda: control.renewals >= 1)
        beats = control.beats
        wait_for(lambda: control.beats >= beats + 2)

        assert not control.lost.is_set()
        assert "lease rejected" not in control.log.getvalue()


def test_idle_workers_heartbeat_between_polls(monkeypatch: pytest.MonkeyPatch) -> None:
    beats: list[float] = []
    monkeypatch.setattr(runner, "record_heartbeat", lambda *args: beats.append(time.monotonic()))
    monkeypatch.setattr(runner, "recover_expired_jobs", lambda *args: 0)
    monkeypatch.setattr(runner, "process_one", lambda ctx: False)
    ctx = runner.open_worker(settings(), "idle")
    thread = threading.Thread(target=runner.run_loop, args=(ctx,))
    try:
        thread.start()
        wait_for(lambda: len(beats) >= 4)
    finally:
        ctx.stop.set()
        thread.join(timeout=5)
        runner.close_worker(ctx)

    assert not thread.is_alive()
    assert all(b - a > 0.02 for a, b in pairwise(beats))  # Paced.


def test_a_failing_idle_heartbeat_is_logged_and_does_not_stop_the_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = io.StringIO()
    configure_logging("INFO", log)
    calls: list[int] = []

    def failing(*args: object) -> None:
        calls.append(1)
        raise OperationalError("UPDATE", None, Exception("hunter2"))

    monkeypatch.setattr(runner, "record_heartbeat", failing)
    monkeypatch.setattr(runner, "recover_expired_jobs", lambda *args: 0)
    monkeypatch.setattr(runner, "process_one", lambda ctx: False)
    ctx = runner.open_worker(settings(), "idle-outage")
    thread = threading.Thread(target=runner.run_loop, args=(ctx,))
    try:
        thread.start()
        wait_for(lambda: len(calls) >= 3)
    finally:
        ctx.stop.set()
        thread.join(timeout=5)
        runner.close_worker(ctx)

    assert "heartbeat failed" in log.getvalue()
    assert "hunter2" not in log.getvalue()


def test_database_outage_backoff_is_capped_at_the_heartbeat_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []

    def unavailable(ctx: runner.WorkerContext) -> bool:
        raise OperationalError("SELECT", None, Exception("down"))

    def record_wait(event: threading.Event, seconds: float) -> bool:
        delays.append(seconds)
        if len(delays) == 8:
            event.set()
        return event.is_set()

    monkeypatch.setattr(runner, "recover_expired_jobs", lambda *args: 0)
    monkeypatch.setattr(runner, "process_one", unavailable)
    monkeypatch.setattr(runner, "sleep_unless", record_wait)
    monkeypatch.setattr(runner, "record_heartbeat", lambda *args: True)
    ctx = runner.open_worker(
        settings(worker_heartbeat_interval_seconds=5, worker_poll_max_seconds=2), "w"
    )
    try:
        runner.run_loop(ctx)
    finally:
        runner.close_worker(ctx)

    # Doubling from 1 s, never above the heartbeat interval, never a zero wait.
    assert delays == [1, 2, 4, 5, 5, 5, 5, 5]


def test_the_control_thread_heartbeats_immediately_when_an_attempt_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With a 6 s interval, only an immediate first beat can appear within 3 s.
    with Control(monkeypatch, lambda n: True, worker_heartbeat_interval_seconds=6) as control:
        wait_for(lambda: control.beats >= 1, timeout=3)


# --- TF-010: the DRAINING transition is retried until it is persisted ---------------------


def unavailable_state(*args: Any) -> None:
    raise OperationalError("UPDATE", None, Exception("hunter2"))


def drain_settings() -> dict[str, Any]:
    return {
        "worker_lease_seconds": 30,
        "worker_renew_interval_seconds": 5,
        "worker_heartbeat_interval_seconds": 5,
    }


def test_a_failed_draining_update_is_retried_at_a_bounded_interval_until_persisted(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    calls: list[str] = []

    def drain(sessions: Any, worker_id: Any, state: str) -> None:
        calls.append(state)
        if len(calls) <= 2:
            unavailable_state()

    with Control(monkeypatch, lambda n: True, set_state=drain, **drain_settings()) as control:
        control.ctx.stop.set()
        wait_for(lambda: len(calls) == 1)  # The first attempt fails.
        time.sleep(0.6)
        assert len(calls) == 1  # No tight loop: the retry is not due yet.

        for expected in (2, 3):  # One retry per interval, and the third succeeds.
            fake_clock.advance(5)
            wait_for(lambda expected=expected: len(calls) == expected)
        beats, renewals = control.beats, control.renewals
        fake_clock.advance(20)  # Persisted: no more attempts, yet supervision carries on.
        wait_for(lambda: control.beats > beats and control.renewals > renewals)
        time.sleep(0.3)

        assert calls == ["DRAINING"] * 3
        assert not control.lost.is_set()
        assert "hunter2" not in control.log.getvalue()


def test_draining_retries_during_a_persistent_failure_stay_bounded_and_do_not_block_supervision(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    calls: list[str] = []

    def drain(sessions: Any, worker_id: Any, state: str) -> None:
        calls.append(state)
        unavailable_state()

    with Control(monkeypatch, lambda n: True, set_state=drain, **drain_settings()) as control:
        control.ctx.stop.set()
        wait_for(lambda: len(calls) == 1)
        for expected in (2, 3, 4):
            beats, renewals = control.beats, control.renewals
            time.sleep(0.4)
            assert len(calls) == expected - 1  # Paced by the interval, not by passes.
            fake_clock.advance(5)
            wait_for(lambda expected=expected: len(calls) == expected)
            wait_for(
                lambda before=(beats, renewals): (
                    (control.beats, control.renewals) > before
                    and control.beats > before[0]
                    and control.renewals > before[1]
                )
            )

        assert not control.lost.is_set()  # A failing DRAINING update is not a lost lease.
        assert "lease rejected" not in control.log.getvalue()


# --- TF-012: conservative ownership bounds ------------------------------------------------


def test_a_renewal_acknowledged_after_the_confirmed_window_is_not_trusted(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    def acknowledged_late(call: int) -> bool:
        fake_clock.advance(100)  # The database acted, but the answer arrives far too late.
        return True

    with Control(monkeypatch, acknowledged_late, worker_lease_seconds=1) as control:
        wait_for(control.lost.is_set)
        time.sleep(0.3)

        assert control.renewals == 1  # Not renewed again on a window already in the past.
        assert control.cancel.is_set()
        assert "lease unconfirmed" in control.log.getvalue()


def test_the_first_renewal_comes_early_when_most_of_the_window_is_already_gone(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    started = fake_clock.monotonic() - 29.7  # A slow claim left 0.3 s of a 30 s window.

    with Control(monkeypatch, lambda n: True, claimed_at=started, **drain_settings()) as control:
        wait_for(lambda: control.renewals >= 1, timeout=3)  # Not after the 5 s interval.


def test_renewal_failures_are_tolerated_inside_the_window_and_distrusted_beyond_it(
    monkeypatch: pytest.MonkeyPatch, fake_clock: Any
) -> None:
    failing = [True]

    def renew(call: int) -> bool:
        if failing[0]:
            raise_unavailable(call)
        return True

    settings_ = {
        "worker_lease_seconds": 10,
        "worker_renew_interval_seconds": 1,
        "worker_heartbeat_interval_seconds": 1,
    }
    with Control(monkeypatch, renew, claimed_at=fake_clock.monotonic(), **settings_) as control:

        def step(seconds: float, renewals: int) -> None:
            fake_clock.advance(seconds)
            wait_for(lambda: control.renewals >= renewals)
            time.sleep(0.15)

        step(1.1, 1)
        step(1.1, 2)
        assert not control.lost.is_set()  # Two transient failures, 8 s of window left.
        failing[0] = False
        step(1.1, 3)  # A success renews the window from this attempt's start.
        failing[0] = True
        step(4, 4)
        assert not control.lost.is_set()
        step(7, 5)  # Now longer than a lease since the last confirmation.

        assert control.lost.is_set()
        assert "lease unconfirmed" in control.log.getvalue()
        assert control.renewals == 5  # And no further renewals are attempted.


# --- Retry backoff respects short heartbeat intervals ------------------------------------


def test_the_first_outage_backoff_also_respects_a_short_heartbeat_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delays: list[float] = []

    def unavailable(ctx: runner.WorkerContext) -> bool:
        raise OperationalError("SELECT", None, Exception("down"))

    def record_wait(event: threading.Event, seconds: float) -> bool:
        delays.append(seconds)
        if len(delays) == 4:
            event.set()
        return event.is_set()

    monkeypatch.setattr(runner, "recover_expired_jobs", lambda *args: 0)
    monkeypatch.setattr(runner, "process_one", unavailable)
    monkeypatch.setattr(runner, "sleep_unless", record_wait)
    monkeypatch.setattr(runner, "record_heartbeat", lambda *args: True)
    ctx = runner.open_worker(settings(worker_heartbeat_interval_seconds=0.5), "short")
    try:
        runner.run_loop(ctx)
    finally:
        runner.close_worker(ctx)

    assert delays == [0.5, 0.5, 0.5, 0.5]  # Never above the heartbeat interval, even the first.


def test_recovery_failure_backs_off_and_retries_before_claiming(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = runner.open_worker(settings(), "recover-outage")
    events: list[str] = []

    def recover(*args: object) -> int:
        events.append("recover")
        if events.count("recover") == 1:
            raise OperationalError("SELECT", None, Exception("down"))
        return 0

    def wait(event: threading.Event, seconds: float) -> bool:
        events.append("backoff")
        return False

    def process(context: runner.WorkerContext) -> bool:
        events.append("claim")
        context.stop.set()
        return False

    monkeypatch.setattr(runner, "recover_expired_jobs", recover)
    monkeypatch.setattr(runner, "sleep_unless", wait)
    monkeypatch.setattr(runner, "process_one", process)
    monkeypatch.setattr(runner, "beat", lambda *args: None)
    try:
        runner.run_loop(ctx, exit_when_idle=True)
    finally:
        runner.close_worker(ctx)
    assert events == ["recover", "backoff", "recover", "claim"]
