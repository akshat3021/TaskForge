"""Watchdog behavior without a database; hard exit is tested only in a child process."""

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from taskforge.worker import watchdog as watchdog_module
from taskforge.worker.watchdog import WATCHDOG_EXIT_CODE, AttemptWatchdog


def test_early_completion_disarms_and_joins_watchdog() -> None:
    cancel = threading.Event()
    with AttemptWatchdog(time.monotonic() + 60, 2, cancel) as watchdog:
        pass
    assert not watchdog.expired
    assert not cancel.is_set()
    assert not watchdog._thread.is_alive()


def test_expired_watchdog_requests_cooperative_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exits: list[int] = []
    monkeypatch.setattr(watchdog_module.os, "_exit", exits.append)
    cancel = threading.Event()
    with AttemptWatchdog(time.monotonic() - 1, 20, cancel) as watchdog:
        assert cancel.wait(10)
    assert watchdog.expired
    assert not watchdog._thread.is_alive()
    assert exits == []


def test_exception_also_disarms_watchdog() -> None:
    cancel = threading.Event()
    with pytest.raises(RuntimeError), AttemptWatchdog(time.monotonic() + 60, 2, cancel) as watchdog:
        raise RuntimeError("handler failed")
    assert not watchdog._thread.is_alive()
    assert not cancel.is_set()


def test_late_completion_is_detected_even_if_timer_has_not_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(AttemptWatchdog, "_watch", lambda self: self._done.wait())
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(watchdog_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    cancel = threading.Event()
    with AttemptWatchdog(60, 2, cancel) as watchdog:
        clock.now = 61
    assert watchdog.expired
    assert not watchdog._thread.is_alive()


def test_uncooperative_handler_terminates_child_process() -> None:
    script = """
import sys
import threading
import time
sys.path.insert(0, sys.argv[1])
from taskforge.worker.watchdog import AttemptWatchdog

with AttemptWatchdog(time.monotonic() + 0.2, 0.2, threading.Event()):
    threading.Event().wait(60)
"""
    # The autouse fixture changes cwd to a temporary directory; keep that isolation.
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [sys.executable, "-c", script, str(root)],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == WATCHDOG_EXIT_CODE, result.stderr
