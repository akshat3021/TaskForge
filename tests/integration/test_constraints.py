from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from taskforge.db.models import ApiKey, JobEvent

from .factories import (
    DEADLINE,
    FINISHED,
    LATER,
    NOW,
    add,
    attempt,
    job,
    project,
    running,
    worker,
)


@contextmanager
def violates(session: Session, constraint: str) -> Iterator[None]:
    """Assert that the block is rejected by exactly this database constraint."""
    with pytest.raises(IntegrityError) as error, session.begin_nested():
        yield
    assert error.value.orig.diag.constraint_name == constraint


def rejected(session: Session, constraint: str, row: Any) -> None:
    with violates(session, constraint):
        add(session, row)


def test_valid_jobs_in_every_state_are_accepted(session: Session) -> None:
    owner, machine = project(session), worker(session)

    queued = add(session, job(owner.id))
    add(session, job(owner.id, **running(machine.id)))
    add(session, job(owner.id, **running(machine.id, lease_expires_at=DEADLINE)))
    add(session, job(owner.id, status="RETRY_WAIT", attempt_count=2))
    add(session, job(owner.id, status="SUCCEEDED", attempt_count=1, completed_at=NOW))
    add(session, job(owner.id, status="DEAD_LETTER", attempt_count=3, completed_at=NOW))

    session.refresh(queued)
    assert (queued.status, queued.attempt_count, queued.max_attempts) == ("QUEUED", 0, 3)
    assert queued.available_at.utcoffset() == timedelta(0)
    assert queued.result is None


@pytest.mark.parametrize(
    ("constraint", "fields"),
    [
        ("ck_jobs_status", {"status": "SCHEDULED", "attempt_count": 1}),
        ("ck_jobs_priority", {"priority": -1}),
        ("ck_jobs_priority", {"priority": 10}),
        ("ck_jobs_max_attempts", {"max_attempts": 11}),
        (
            "ck_jobs_attempt_count",
            {"status": "SUCCEEDED", "attempt_count": 4, "completed_at": NOW},
        ),
        ("ck_jobs_attempt_count", {"status": "RETRY_WAIT", "attempt_count": -1}),
        ("ck_jobs_claimable_has_budget", {"status": "RETRY_WAIT", "attempt_count": 3}),
        ("ck_jobs_queued_unattempted", {"attempt_count": 1}),
        ("ck_jobs_completed_when_terminal", {"completed_at": NOW}),
        ("ck_jobs_completed_when_terminal", {"status": "SUCCEEDED", "attempt_count": 1}),
        ("ck_jobs_payload_object", {"payload": [1]}),
        ("ck_jobs_idempotency_key_length", {"idempotency_key": ""}),
        ("ck_jobs_fingerprint_sha256", {"request_fingerprint": "nope"}),
    ],
)
def test_invalid_job_values_are_rejected(
    session: Session, constraint: str, fields: dict[str, Any]
) -> None:
    rejected(session, constraint, job(project(session).id, **fields))


@pytest.mark.parametrize(
    "missing", ["worker_id", "lease_token", "lease_expires_at", "attempt_deadline_at"]
)
def test_running_job_needs_every_ownership_field(session: Session, missing: str) -> None:
    fields = running(worker(session).id, **{missing: None})

    rejected(session, "ck_jobs_ownership", job(project(session).id, **fields))


@pytest.mark.parametrize(
    "present", ["worker_id", "lease_token", "lease_expires_at", "attempt_deadline_at"]
)
def test_job_that_is_not_running_has_no_ownership_field(session: Session, present: str) -> None:
    value = running(worker(session).id)[present]

    rejected(session, "ck_jobs_ownership", job(project(session).id, **{present: value}))


def test_lease_cannot_outlive_the_attempt_deadline(session: Session) -> None:
    fields = running(worker(session).id, lease_expires_at=DEADLINE + timedelta(microseconds=1))

    rejected(session, "ck_jobs_lease_within_deadline", job(project(session).id, **fields))


def test_idempotency_keys_are_unique_per_project_and_optional(session: Session) -> None:
    first, second = project(session), project(session)
    add(session, job(first.id, idempotency_key="k"))
    add(session, job(second.id, idempotency_key="k"))
    add(session, job(first.id))
    add(session, job(first.id))

    rejected(session, "uq_jobs_project_id_idempotency_key", job(first.id, idempotency_key="k"))


def test_attempt_numbers_are_unique_and_only_one_attempt_is_open(session: Session) -> None:
    machine = worker(session)
    parent = add(session, job(project(session).id, **running(machine.id)))
    add(session, attempt(parent.id, machine.id, **FINISHED))

    rejected(
        session, "uq_job_attempts_job_id_attempt_number", attempt(parent.id, machine.id, **FINISHED)
    )
    add(session, attempt(parent.id, machine.id, attempt_number=2))
    rejected(session, "uq_job_attempts_open", attempt(parent.id, machine.id, attempt_number=3))


@pytest.mark.parametrize(
    ("constraint", "fields"),
    [
        ("ck_job_attempts_completion_fields", {"finished_at": LATER}),
        ("ck_job_attempts_completion_fields", {"outcome": "SUCCEEDED"}),
        ("ck_job_attempts_error_when_finished", {"error": "boom"}),
        ("ck_job_attempts_finish_after_start", FINISHED | {"finished_at": NOW - timedelta(1)}),
        ("ck_job_attempts_deadline_after_start", {"deadline_at": NOW}),
        ("ck_job_attempts_outcome", FINISHED | {"outcome": "MAYBE"}),
        ("ck_job_attempts_duration", FINISHED | {"duration_ms": -1}),
    ],
)
def test_invalid_attempts_are_rejected(
    session: Session, constraint: str, fields: dict[str, Any]
) -> None:
    machine = worker(session)
    parent = add(session, job(project(session).id))

    rejected(session, constraint, attempt(parent.id, machine.id, **fields))


def test_rows_cannot_reference_missing_parents(session: Session) -> None:
    owner, machine = project(session), worker(session)
    parent = add(session, job(owner.id))

    rejected(session, "fk_jobs_project_id", job(parent.id))
    rejected(session, "fk_job_attempts_job_id", attempt(owner.id, machine.id))
    rejected(session, "fk_job_attempts_worker_id", attempt(parent.id, owner.id))
    rejected(session, "fk_job_events_job_id", JobEvent(job_id=owner.id, event_type="X"))


def test_an_event_may_only_reference_an_attempt_of_its_own_job(session: Session) -> None:
    owner, machine = project(session), worker(session)
    first, second = add(session, job(owner.id)), add(session, job(owner.id))
    record = add(session, attempt(first.id, machine.id))
    add(session, JobEvent(job_id=first.id, event_type="SUBMITTED"))
    add(session, JobEvent(job_id=first.id, attempt_id=record.id, event_type="CLAIMED"))

    rejected(
        session,
        "fk_job_events_attempt_same_job",
        JobEvent(job_id=second.id, attempt_id=record.id, event_type="CLAIMED"),
    )


def test_referenced_rows_cannot_be_deleted(session: Session) -> None:
    owner = project(session)
    add(session, job(owner.id))

    with violates(session, "fk_jobs_project_id"):
        session.delete(owner)
        session.flush()


@pytest.mark.parametrize(
    ("constraint", "fields"),
    [
        ("ck_api_keys_digest_sha256", {"secret_digest": b"short"}),
        ("ck_api_keys_expiry_after_creation", {"expires_at": NOW - timedelta(days=1)}),
    ],
)
def test_invalid_api_keys_are_rejected(
    session: Session, constraint: str, fields: dict[str, Any]
) -> None:
    values = {"key_id": "k", "project_id": project(session).id, "secret_digest": bytes(32)}

    rejected(session, constraint, ApiKey(**(values | fields)))
