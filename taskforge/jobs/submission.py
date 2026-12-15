"""Validate, fingerprint and persist a job submission."""

import hashlib
import json
import math
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NoReturn
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from taskforge.db.models import MAX_ATTEMPTS_LIMIT, Job, JobEvent
from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.registry import TASKS

MAX_BODY_BYTES = 128 * 1024  # Raw body: leaves room for \uXXXX escaping of a 64 KiB payload.
MAX_PAYLOAD_BYTES = 64 * 1024  # Canonical UTF-8 serialization of the payload.
MAX_SCHEDULE_AHEAD = timedelta(days=365)
DEFAULT_PRIORITY = 5
_FINGERPRINT_VERSION = 1


class SubmissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    task_type: str = Field(min_length=1, max_length=100)
    payload: dict[str, Any]
    priority: int = Field(default=DEFAULT_PRIORITY, ge=0, le=9)
    max_attempts: int = Field(default=3, ge=1, le=MAX_ATTEMPTS_LIMIT)
    scheduled_at: AwareDatetime | None = None


@dataclass(frozen=True)
class Submission:
    """A validated, normalized request."""

    task_type: str
    payload: dict[str, Any]
    priority: int
    max_attempts: int
    scheduled_at: datetime | None
    fingerprint: str


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def _reject(message: str, fields: list[dict[str, str]] | None = None) -> NoReturn:
    raise RequestRejected(422, "invalid_request", message, fields)


def _field_errors(error: ValidationError, prefix: str = "") -> list[dict[str, str]]:
    # Locations and messages only; `input` would echo the submitted values.
    return [
        {
            "field": (prefix + ".".join(str(part) for part in item["loc"]))[:100],
            "message": item["msg"],
        }
        for item in error.errors(include_input=False, include_url=False)[:10]
    ]


def _contains_nul(value: object) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_contains_nul(part) for item in value.items() for part in item)
    return isinstance(value, list) and any(_contains_nul(item) for item in value)


def _check_json(body: bytes) -> None:
    """Reject what Python's parser accepts but JSON or PostgreSQL's jsonb does not."""

    def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key")
        return dict(pairs)

    def finite(text: str) -> float:
        number = float(text)
        if not math.isfinite(number):
            raise ValueError("non-finite number")
        return number

    try:
        document = json.loads(
            body.decode(), object_pairs_hook=unique_keys, parse_float=finite, parse_constant=finite
        )
        _canonical(document)  # Raises for lone surrogates.
        if _contains_nul(document):  # jsonb cannot store U+0000.
            raise ValueError("NUL character")
    except (ValueError, RecursionError):
        raise RequestRejected(
            400,
            "invalid_json",
            "Body must be UTF-8 JSON without duplicate keys, non-finite numbers, "
            "NUL characters or unpaired surrogates",
        ) from None


def parse_submission(body: bytes, enabled_tasks: Collection[str]) -> Submission:
    _check_json(body)
    try:
        request = SubmissionRequest.model_validate_json(body)
    except ValidationError as error:
        _reject("Request validation failed", _field_errors(error))

    task = TASKS.get(request.task_type)
    if task is None:
        raise RequestRejected(422, "unknown_task_type", "Unknown task type")
    if task.name not in enabled_tasks:
        raise RequestRejected(422, "task_not_enabled", "This task type is not enabled")
    if len(_canonical(request.payload)) > MAX_PAYLOAD_BYTES:
        raise RequestRejected(413, "payload_too_large", "Payload exceeds 64 KiB")
    try:
        payload = task.payload_model.model_validate(request.payload).model_dump()
    except ValidationError as error:
        _reject("Payload validation failed", _field_errors(error, "payload."))

    scheduled_at = None
    if request.scheduled_at is not None:
        try:
            scheduled_at = request.scheduled_at.astimezone(UTC)
        except OverflowError:
            _reject("scheduled_at is out of range")
        if scheduled_at - datetime.now(UTC) > MAX_SCHEDULE_AHEAD:
            _reject("scheduled_at may be at most 365 days ahead")

    fingerprint = hashlib.sha256(
        _canonical(
            {
                "version": _FINGERPRINT_VERSION,
                "task_type": task.name,
                "payload": payload,
                "priority": request.priority,
                "max_attempts": request.max_attempts,
                "scheduled_at": scheduled_at.isoformat() if scheduled_at else None,
            }
        )
    ).hexdigest()
    return Submission(
        task.name, payload, request.priority, request.max_attempts, scheduled_at, fingerprint
    )


def submit_job(
    sessions: sessionmaker[Session],
    project_id: UUID,
    submission: Submission,
    idempotency_key: str | None,
) -> tuple[Job, bool]:
    """Insert the job and its SUBMITTED event atomically.

    Returns `(job, created)`. With a key already in use, returns the existing job
    unchanged, or raises 409 if the request differs. Returns only after commit.
    Never retries: after a failed commit the outcome is unknown.
    """
    # A past schedule means "now"; keeping it would let callers jump the queue.
    available_at = (
        func.greatest(submission.scheduled_at, func.now())
        if submission.scheduled_at
        else func.now()
    )
    statement = (
        insert(Job)
        .values(
            project_id=project_id,
            task_type=submission.task_type,
            payload=submission.payload,
            priority=submission.priority,
            max_attempts=submission.max_attempts,
            available_at=available_at,
            idempotency_key=idempotency_key,
            request_fingerprint=submission.fingerprint,
        )
        .on_conflict_do_nothing(index_elements=[Job.project_id, Job.idempotency_key])
        .returning(Job)
    )
    with sessions() as session:  # Closing without a commit rolls back.
        try:
            job = session.scalars(statement).one_or_none()
        except IntegrityError as error:
            if error.orig.diag.constraint_name == "fk_jobs_project_id":
                raise RequestRejected(
                    503,
                    "project_not_configured",
                    "The development project does not exist; see README.md",
                ) from None
            raise

        if job is None:
            # A new statement sees the row that won the conflict (READ COMMITTED).
            job = session.scalars(
                select(Job).where(
                    Job.project_id == project_id, Job.idempotency_key == idempotency_key
                )
            ).one()
            if job.request_fingerprint != submission.fingerprint:
                raise RequestRejected(
                    409,
                    "idempotency_conflict",
                    "This Idempotency-Key was used for a different request",
                )
            return job, False

        session.add(
            JobEvent(
                job_id=job.id,
                event_type="SUBMITTED",
                details={
                    "task_type": job.task_type,
                    "priority": job.priority,
                    "max_attempts": job.max_attempts,
                    "scheduled": submission.scheduled_at is not None,
                },
            )
        )
        session.flush()
        try:
            session.commit()
        except SQLAlchemyError:
            raise RequestRejected(
                503,
                "submission_outcome_unknown",
                "The job may or may not have been saved. Retry with the same Idempotency-Key; "
                "without one, check the job list before resubmitting",
            ) from None
        return job, True
