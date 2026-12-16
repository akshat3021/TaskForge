"""The worker loop: claim one job, run its handler, record the outcome.

The main thread runs handlers and all job transactions. One short-lived control
thread per attempt renews the lease on its own connection. The two threads share
only events, never a database session.

Phase 2A limits: a worker that dies, or loses ownership, leaves its job RUNNING
until Phase 2C recovery exists, and a handler that ignores cancellation cannot be
stopped (there is no watchdog yet).
"""

import logging
import threading
import time
import uuid
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.core.config import Settings
from taskforge.db.engine import (
    SCHEMA_REVISION,
    create_database_engine,
    current_schema_revision,
    describe_database_error,
)
from taskforge.jobs.context import AttemptCancelled, PermanentTaskError, RetryableTaskError
from taskforge.jobs.execution import (
    ClaimedAttempt,
    ClaimOutcomeUnknown,
    FinalizationOutcomeUnknown,
    InvalidResult,
    Outcome,
    claim_next_job,
    finish_attempt,
    register_worker,
    renew_lease,
    set_worker_state,
    validated_result,
)
from taskforge.jobs.registry import TASKS

logger = logging.getLogger("taskforge.worker")

_BACKOFF_START_SECONDS = 1.0
_BACKOFF_MAX_SECONDS = 30.0
_FINALIZE_TRIES = 3


class ControlThreadStalled(Exception):
    """An attempt's lease-control thread did not stop; the worker must not continue."""


class StartupError(Exception):
    """Configuration or schema prevents the worker from running at all."""


@dataclass(frozen=True)
class WorkerContext:
    id: uuid.UUID
    name: str
    settings: Settings
    task_types: frozenset[str]
    sessions: sessionmaker[Session]  # Claim and finalize (main thread only).
    control_sessions: sessionmaker[Session]  # Lease renewal (control thread only).
    engines: tuple[Engine, Engine]
    stop: threading.Event  # No more claims; the current attempt drains.
    force_cancel: threading.Event  # The current attempt is asked to stop early.


def open_worker(
    settings: Settings,
    name: str,
    stop: threading.Event | None = None,
    force_cancel: threading.Event | None = None,
) -> WorkerContext:
    """Create the worker's two single-connection pools. Opens no connection."""
    base = settings.model_copy(update={"db_pool_size": 1, "db_max_overflow": 0})
    control = base.model_copy(
        update={"db_statement_timeout_ms": settings.worker_control_statement_timeout_ms}
    )
    engines = (create_database_engine(base), create_database_engine(control))
    return WorkerContext(
        id=uuid.uuid4(),  # A new identity for every process start.
        name=name,
        settings=settings,
        task_types=frozenset(settings.enabled_tasks),
        sessions=sessionmaker(engines[0], expire_on_commit=False),
        control_sessions=sessionmaker(engines[1], expire_on_commit=False),
        engines=engines,
        stop=stop or threading.Event(),
        force_cancel=force_cancel or threading.Event(),
    )


def close_worker(ctx: WorkerContext) -> None:
    for engine in ctx.engines:
        engine.dispose()


def sleep_unless(event: threading.Event, seconds: float) -> bool:
    """Wait up to `seconds`, returning early (True) if `event` is set.

    Short slices: a long wait cannot be interrupted by Ctrl+C on Windows.
    """
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        if event.wait(min(remaining, 0.25)):
            return True
    return event.is_set()


def _log_database_error(message: str, error: SQLAlchemyError, **context: object) -> None:
    logger.error(message, extra=describe_database_error(error) | context)


def start(ctx: WorkerContext) -> bool:
    """Check the schema and register, retrying while the database is unavailable.

    Returns False if shutdown was requested first. Raises StartupError if the schema
    revision is wrong, which retrying cannot fix.
    """
    delay = _BACKOFF_START_SECONDS
    while not ctx.stop.is_set():
        try:
            revision = current_schema_revision(ctx.engines[0])
            if revision != SCHEMA_REVISION:
                raise StartupError(
                    f"database schema is at revision {revision}, expected {SCHEMA_REVISION}"
                )
            register_worker(ctx.sessions, ctx.id, ctx.name)
            logger.info(
                "worker registered", extra={"worker_id": str(ctx.id), "worker_name": ctx.name}
            )
            return True
        except SQLAlchemyError as error:
            _log_database_error("database unavailable during startup", error)
            sleep_unless(ctx.stop, delay)
            delay = min(delay * 2, _BACKOFF_MAX_SECONDS)
    return False


def shutdown(ctx: WorkerContext) -> None:
    """Record a clean stop. Not called after a crash, so a crash is never shown as clean."""
    try:
        set_worker_state(ctx.sessions, ctx.id, "DRAINING")
        set_worker_state(ctx.sessions, ctx.id, "STOPPED")
    except SQLAlchemyError as error:
        _log_database_error("could not record worker shutdown", error)


def run_handler(claim: ClaimedAttempt, cancel: threading.Event) -> Outcome | None:
    """Run the task handler on this thread. None means the handler was cancelled."""
    task = TASKS[claim.task_type]
    try:
        payload = task.payload_model.model_validate(claim.payload)
    except ValidationError:
        # The database may hold data that predates today's rules, or hand-written rows.
        return Outcome("permanent_error", error="Stored payload failed validation")
    try:
        result = validated_result(task.handler(payload, claim.attempt_number, cancel))
    except AttemptCancelled:
        return None
    except PermanentTaskError as error:
        return Outcome("permanent_error", error=str(error))
    except RetryableTaskError as error:
        return Outcome("retryable_error", error=str(error))
    except InvalidResult:
        return Outcome("permanent_error", error="Handler result was invalid or too large")
    except Exception as error:  # Deliberate: any handler bug must become an outcome.
        logger.error("handler raised", extra={"error_class": type(error).__name__})
        return Outcome("retryable_error", error=f"Unexpected error: {type(error).__name__}")
    return Outcome("succeeded", result=result)


def keep_lease(
    ctx: WorkerContext,
    claim: ClaimedAttempt,
    cancel: threading.Event,
    lost: threading.Event,
    done: threading.Event,
    settling: threading.Event,
) -> None:
    """Control thread: renew the lease, mark DRAINING on shutdown, relay forced cancel.

    Renewal keeps running while the outcome is being recorded, so retries of that
    transaction do not lose ownership. Once `settling` is set, a rejected renewal
    may simply mean the job was just finished, so it is not reported as a loss.
    """
    try:
        _keep_lease(ctx, claim, cancel, lost, done, settling)
    except Exception as error:  # Deliberate: an unprotected lease is worse than a stopped handler.
        logger.error("lease control failed", extra={"error_class": type(error).__name__})
        lost.set()
        cancel.set()


def _keep_lease(
    ctx: WorkerContext,
    claim: ClaimedAttempt,
    cancel: threading.Event,
    lost: threading.Event,
    done: threading.Event,
    settling: threading.Event,
) -> None:
    interval = ctx.settings.worker_renew_interval_seconds
    next_renewal = time.monotonic() + interval
    draining = False
    while not done.wait(min(0.25, interval)):
        if ctx.stop.is_set() and not draining:
            draining = True
            try:
                set_worker_state(ctx.control_sessions, ctx.id, "DRAINING")
            except SQLAlchemyError as error:
                _log_database_error("could not record draining state", error)
        if ctx.force_cancel.is_set():
            cancel.set()
        if time.monotonic() < next_renewal:
            continue
        next_renewal = time.monotonic() + interval
        try:
            renewed = renew_lease(ctx.control_sessions, claim, ctx.settings.worker_lease_seconds)
        except SQLAlchemyError as error:
            # Transient: try again next tick. Finalization re-checks ownership anyway.
            _log_database_error("lease renewal failed", error, job_id=str(claim.job_id))
            continue
        if not renewed:
            if settling.is_set():
                return  # finish_attempt reports whether the outcome was recorded.
            lost.set()
            cancel.set()
            logger.warning("lease lost", extra={"job_id": str(claim.job_id)})
            return


def finalize(ctx: WorkerContext, claim: ClaimedAttempt, outcome: Outcome) -> None:
    """Record the outcome. The handler is never re-run because recording failed."""
    for attempt in range(1, _FINALIZE_TRIES + 1):
        try:
            if finish_attempt(ctx.sessions, claim, outcome):
                logger.info(
                    "attempt finished",
                    extra={"job_id": str(claim.job_id), "outcome": outcome.kind},
                )
            else:
                logger.warning(
                    "ownership lost; outcome discarded", extra={"job_id": str(claim.job_id)}
                )
            return
        except FinalizationOutcomeUnknown:
            logger.error("finalization outcome unknown", extra={"job_id": str(claim.job_id)})
            return
        except SQLAlchemyError as error:  # Rolled back, so trying again is safe.
            _log_database_error("finalization failed", error, job_id=str(claim.job_id))
            if attempt == _FINALIZE_TRIES:
                return
            time.sleep(0.5 * attempt)


def process_one(ctx: WorkerContext) -> bool:
    """Claim and run at most one job. Returns whether a job was claimed.

    Raises ClaimOutcomeUnknown or SQLAlchemyError if claiming failed; the handler
    does not run in either case.
    """
    claim = claim_next_job(ctx.sessions, ctx.id, ctx.task_types, ctx.settings.worker_lease_seconds)
    if claim is None:
        return False
    logger.info(
        "attempt started",
        extra={
            "job_id": str(claim.job_id),
            "task_type": claim.task_type,
            "attempt": claim.attempt_number,
        },
    )
    cancel, lost, done, settling = (threading.Event() for _ in range(4))
    control = threading.Thread(
        target=keep_lease,
        args=(ctx, claim, cancel, lost, done, settling),
        name="lease-control",
        daemon=True,
    )
    control.start()
    try:
        outcome = run_handler(claim, cancel)
        settling.set()
        if lost.is_set():
            logger.warning("ownership lost; result discarded", extra={"job_id": str(claim.job_id)})
        else:
            if outcome is None:  # Cancelled by a forced shutdown while still the owner.
                outcome = Outcome("retryable_error", error="Cancelled by worker shutdown")
            finalize(ctx, claim, outcome)
    finally:
        done.set()
        control.join(timeout=ctx.settings.worker_control_join_timeout_seconds)
        if control.is_alive():
            # A thread cannot be killed. Without confirmation that it stopped, its pool and
            # lease state are unknown, so no further job may start: the caller ends the process.
            logger.error("lease control thread did not stop", extra={"job_id": str(claim.job_id)})
            raise ControlThreadStalled
    return True


def run_loop(ctx: WorkerContext, *, exit_when_idle: bool = False) -> None:
    """Process jobs until shutdown, polling adaptively and backing off on database errors."""
    settings = ctx.settings
    poll = settings.worker_poll_min_seconds
    backoff = _BACKOFF_START_SECONDS
    while not ctx.stop.is_set():
        try:
            worked = process_one(ctx)
        except SQLAlchemyError as error:
            _log_database_error("claim failed", error)
        except ClaimOutcomeUnknown:  # The job may be RUNNING and abandoned (Phase 2C recovers it).
            logger.error("claim outcome unknown")
        else:
            backoff = _BACKOFF_START_SECONDS
            if worked:
                poll = settings.worker_poll_min_seconds
                continue
            if exit_when_idle:
                return
            sleep_unless(ctx.stop, poll)
            poll = min(poll * 2, settings.worker_poll_max_seconds)
            continue
        sleep_unless(ctx.stop, backoff)
        backoff = min(backoff * 2, _BACKOFF_MAX_SECONDS)
