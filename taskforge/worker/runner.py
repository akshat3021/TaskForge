"""The worker loop: claim one job, run its handler, record the outcome.

The main thread runs handlers and all job transactions, and heartbeats between polls.
One short-lived control thread per attempt, on its own connection, heartbeats,
renews the lease and persists DRAINING. The two threads share only events, never a
database session.

Current limits: a worker that dies, loses ownership or has a claim acknowledged too
late leaves its job RUNNING until a worker recovers its expired lease. A separate
watchdog requests cancellation at the deadline and terminates an uncooperative worker.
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
    ownership_state,
    record_heartbeat,
    register_worker,
    renew_lease,
    set_worker_state,
    validated_result,
)
from taskforge.jobs.recovery import recover_expired_jobs
from taskforge.jobs.registry import TASKS
from taskforge.worker.watchdog import AttemptWatchdog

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
    claimed_at: float | None = None,
) -> None:
    """Control thread for one attempt: heartbeat, renew the lease, relay shutdown.

    `claimed_at` is the monotonic time taken just before the claim began. Renewal keeps
    running while the outcome is recorded, so retries of that transaction do not lose
    ownership. Once `settling` is set, a rejected renewal may simply mean the job was
    just finished, so it is not reported as a loss.
    """
    try:
        _keep_lease(ctx, claim, cancel, lost, done, settling, claimed_at)
    except Exception as error:  # Deliberate: an unprotected lease is worse than a stopped handler.
        logger.error("lease control failed", extra={"error_class": type(error).__name__})
        lost.set()
        cancel.set()


def ownership_window(
    settings: Settings, claim: ClaimedAttempt, claimed_at: float
) -> tuple[float, float]:
    """Local monotonic times: until when ownership is certain, and the earliest the deadline can be.

    `claimed_at` was taken before the claim began, so the database acted no earlier and
    both bounds can only be too early, never too late.
    """
    runtime = TASKS[claim.task_type].max_runtime_seconds
    return claimed_at + min(settings.worker_lease_seconds, runtime), claimed_at + runtime


def _next_renewal(now: float, owned_until: float, renew_every: float, floor: float) -> float:
    """When to renew next: every interval, sooner if the certain window is running out."""
    remaining = owned_until - now
    if remaining <= 0:
        return now + renew_every  # Nothing left to protect; do not retry in a tight loop.
    return now + max(floor, min(renew_every, remaining / 2))


def _keep_lease(
    ctx: WorkerContext,
    claim: ClaimedAttempt,
    cancel: threading.Event,
    lost: threading.Event,
    done: threading.Event,
    settling: threading.Event,
    claimed_at: float | None,
) -> None:
    settings = ctx.settings
    renew_every = settings.worker_renew_interval_seconds
    beat_every = settings.worker_heartbeat_interval_seconds
    wake_every = min(0.25, renew_every, beat_every)
    started = time.monotonic() if claimed_at is None else claimed_at
    owned_until, local_deadline = ownership_window(settings, claim, started)
    now = time.monotonic()
    # The first heartbeat is due at once: the idle loop's last one may be a full interval old.
    next_beat, next_drain = now, now
    next_renewal = _next_renewal(now, owned_until, renew_every, wake_every)
    renewing, drain_persisted = True, False
    job = str(claim.job_id)
    while not done.wait(wake_every):
        now = time.monotonic()
        if ctx.stop.is_set() and not drain_persisted and now >= next_drain:
            try:  # Idempotent, and it never touches a STOPPED worker.
                set_worker_state(ctx.control_sessions, ctx.id, "DRAINING")
                drain_persisted = True
            except SQLAlchemyError as error:
                _log_database_error("could not record draining state", error)
                next_drain = time.monotonic() + beat_every  # Retry at a bounded pace.
        if ctx.force_cancel.is_set():
            cancel.set()
        now = time.monotonic()  # Refreshed: the calls above may have blocked.
        if now >= next_beat:  # Independent of renewal: it continues after ownership is lost.
            next_beat = now + beat_every
            beat(ctx, ctx.control_sessions)
        if not renewing:
            continue
        now = time.monotonic()
        if now >= next_renewal:
            attempt_started = now  # Taken before the call, so a late answer cannot inflate it.
            try:
                renewed: bool | None = renew_lease(
                    ctx.control_sessions, claim, settings.worker_lease_seconds
                )
            except SQLAlchemyError as error:
                # Connectivity, not an ownership verdict. The commit may or may not have
                # applied; ask again while ownership may still be valid.
                _log_database_error("lease renewal failed", error, job_id=job)
                renewed = None
            now = time.monotonic()  # After the call: it may have taken long to be acknowledged.
            if renewed is False:
                renewing = False
                if not settling.is_set():
                    lost.set()
                    cancel.set()
                    reason = ownership_state(ctx.control_sessions, claim)
                    logger.warning("lease rejected", extra={"job_id": job, "reason": reason})
                continue
            if renewed:
                owned_until = min(attempt_started + settings.worker_lease_seconds, local_deadline)
            next_renewal = _next_renewal(now, owned_until, renew_every, wake_every)
        if not settling.is_set() and time.monotonic() >= owned_until:
            # Renewals failed, or were acknowledged too late, to confirm ownership any longer.
            # PostgreSQL stays the authority, but this attempt's result is no longer trusted.
            renewing = False
            lost.set()
            cancel.set()
            logger.warning("lease unconfirmed", extra={"job_id": job})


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

    Once shutdown has been requested no new claim is started. A signal cannot be made
    atomic with a database transaction, so a claim that was already in flight when it
    arrived is still run to completion and recorded.

    Raises ClaimOutcomeUnknown or SQLAlchemyError if claiming failed; the handler
    does not run in either case.
    """
    if ctx.stop.is_set():
        return (
            False  # Shutdown was observed: do not start a claim. One already in flight completes.
        )
    claimed_at = time.monotonic()  # Before the claim, so local bounds are never optimistic.
    claim = claim_next_job(ctx.sessions, ctx.id, ctx.task_types, ctx.settings.worker_lease_seconds)
    if claim is None:
        return False
    owned_until, deadline = ownership_window(ctx.settings, claim, claimed_at)
    if time.monotonic() >= owned_until:
        # The commit was acknowledged after the confirmed window had passed, so ownership
        # cannot be vouched for. Nothing runs; the job waits for recovery like any lost attempt.
        logger.warning(
            "claim acknowledged after its ownership window; attempt abandoned",
            extra={"job_id": str(claim.job_id)},
        )
        return True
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
        args=(ctx, claim, cancel, lost, done, settling, claimed_at),
        name="lease-control",
        daemon=True,
    )
    control.start()
    try:
        with AttemptWatchdog(
            deadline, ctx.settings.worker_watchdog_grace_seconds, cancel
        ) as watchdog:
            # Startup/logging may consume the remaining execution window.
            outcome = run_handler(claim, cancel) if time.monotonic() < deadline else None
        settling.set()
        if watchdog.expired:
            # The local bound is conservative. Do not finalize even if the database
            # would still accept the outcome; recovery alone closes the expired attempt.
            logger.warning(
                "execution deadline reached; outcome discarded", extra={"job_id": str(claim.job_id)}
            )
        elif lost.is_set():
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


def beat(ctx: WorkerContext, sessions: sessionmaker[Session]) -> None:
    """Record a heartbeat; a failure is logged and never treated as lost ownership."""
    try:
        record_heartbeat(sessions, ctx.id)
    except SQLAlchemyError as error:
        _log_database_error("heartbeat failed", error)


def run_loop(ctx: WorkerContext, *, exit_when_idle: bool = False) -> None:
    """Process jobs until shutdown, polling adaptively and backing off on database errors.

    The loop heartbeats between polls (while an attempt runs, its control thread does).
    Recover one bounded batch before claiming, initially and then at the configured interval.
    Backoff is capped at the heartbeat interval so a worker resumes heartbeating promptly
    when the database returns.
    """
    settings = ctx.settings
    poll = settings.worker_poll_min_seconds
    backoff_max = min(_BACKOFF_MAX_SECONDS, settings.worker_heartbeat_interval_seconds)
    backoff_start = min(_BACKOFF_START_SECONDS, backoff_max)
    backoff = backoff_start
    next_recovery = time.monotonic()
    next_beat = next_recovery + settings.worker_heartbeat_interval_seconds
    while not ctx.stop.is_set():
        if time.monotonic() >= next_beat:
            next_beat = time.monotonic() + settings.worker_heartbeat_interval_seconds
            beat(ctx, ctx.sessions)
        if ctx.stop.is_set():
            return
        operation = "claim"
        try:
            if time.monotonic() >= next_recovery:
                operation = "recovery"
                recovered = recover_expired_jobs(ctx.sessions, settings.worker_recovery_batch_size)
                next_recovery = time.monotonic() + settings.worker_recovery_interval_seconds
                if recovered:
                    logger.info("expired attempts recovered", extra={"count": recovered})
            operation = "claim"
            worked = process_one(ctx)
        except SQLAlchemyError as error:
            _log_database_error(f"{operation} failed", error)
        except ClaimOutcomeUnknown:  # Recover the abandoned job after lease expiry.
            logger.error("claim outcome unknown")
        else:
            backoff = backoff_start
            if worked:
                poll = settings.worker_poll_min_seconds
                continue
            if exit_when_idle:
                return
            sleep_unless(ctx.stop, poll)
            poll = min(poll * 2, settings.worker_poll_max_seconds)
            continue
        sleep_unless(ctx.stop, backoff)
        backoff = min(backoff * 2, backoff_max)
