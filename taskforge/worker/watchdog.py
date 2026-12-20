"""Per-handler deadline enforcement, independent of database control calls."""

import os
import threading
import time

WATCHDOG_EXIT_CODE = 124


class AttemptWatchdog:
    """Request cancellation at the local deadline, then fail-stop the worker.

    Only the handler is supervised here. Disarm and join before finalization so
    this attempt's watchdog can never terminate a later attempt.
    """

    def __init__(self, deadline: float, grace: float, cancel: threading.Event) -> None:
        self.deadline = deadline
        self.grace = grace
        self.cancel = cancel
        self.expired = False
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._watch, name="attempt-watchdog", daemon=True)

    def _watch(self) -> None:
        if self._done.wait(max(0, self.deadline - time.monotonic())):
            return
        with self._lock:
            if self._done.is_set():
                return
            self.cancel.set()
        if self._done.wait(self.grace):
            return
        with self._lock:
            if not self._done.is_set():
                # No logging, DB access or cleanup: all can block. A separate worker will
                # recover the lease. The lock serializes this decision with disarming.
                os._exit(WATCHDOG_EXIT_CODE)

    def __enter__(self) -> "AttemptWatchdog":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        with self._lock:
            # Even if the timer thread was delayed by scheduling, reject a late return.
            self.expired = time.monotonic() >= self.deadline
            self._done.set()
        self._thread.join()
