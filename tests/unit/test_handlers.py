"""Handlers, backoff, result validation and the outcome mapping. No PostgreSQL needed."""

import hashlib
import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from taskforge.jobs.context import AttemptCancelled, PermanentTaskError, RetryableTaskError
from taskforge.jobs.execution import (
    ClaimedAttempt,
    InvalidResult,
    owns_attempt,
    validated_result,
)
from taskforge.jobs.registry import TASKS
from taskforge.jobs.retry import retry_delay_seconds
from taskforge.worker.runner import run_handler


def run(task: str, payload: dict[str, Any], attempt: int = 1, cancel: Any = None) -> dict[str, Any]:
    definition = TASKS[task]
    model = definition.payload_model.model_validate(payload)
    return definition.handler(model, attempt, cancel or threading.Event())


@pytest.mark.parametrize(
    ("text", "digest"),
    [
        ("abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
        ("", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ],
)
def test_sha256_matches_the_published_vectors(text: str, digest: str) -> None:
    assert run("text.sha256", {"text": text}) == {"sha256": digest}


def test_sha256_hashes_the_utf8_encoding() -> None:
    expected = hashlib.sha256(b"\xc3\xa9").hexdigest()  # "é" is two bytes in UTF-8.

    assert run("text.sha256", {"text": "é"})["sha256"] == expected


@pytest.mark.parametrize(
    ("text", "words"),
    [("", 0), ("   \n\t ", 0), ("one", 1), (" a  b\tc\nd ", 4), ("a\u00a0b\u2003c", 3)],
)
def test_word_count_splits_on_any_whitespace(text: str, words: int) -> None:
    assert run("text.word_count", {"text": text}) == {"words": words}


@pytest.mark.parametrize(
    ("values", "total"),
    [
        ([10, 20, 30, 40], 100),
        ([-5, 5], 0),
        ([0.1, 0.2, 0.3], 0.6),  # fsum: no accumulated rounding error.
        ([1, 2.5], 3.5),
        ([10**12] * 1000, 10**15),
    ],
)
def test_sum_is_exact_for_integers_and_accurate_for_floats(values: list[Any], total: Any) -> None:
    result = run("math.sum", {"values": values})["sum"]

    assert result == total
    assert type(result) is int if all(isinstance(v, int) for v in values) else float


def test_sleep_waits_and_stops_promptly_when_cancelled() -> None:
    assert run("demo.sleep", {"seconds": 0}) == {"slept_seconds": 0}
    cancelled = threading.Event()
    cancelled.set()

    with pytest.raises(AttemptCancelled):
        run("demo.sleep", {"seconds": 30}, cancel=cancelled)


def test_fail_until_attempt_uses_the_committed_attempt_number() -> None:
    payload = {"succeed_on_attempt": 3}

    for attempt in (1, 2):
        with pytest.raises(RetryableTaskError):
            run("demo.fail_until_attempt", payload, attempt=attempt)
    assert run("demo.fail_until_attempt", payload, attempt=3) == {"attempt": 3}
    assert run("demo.fail_until_attempt", payload, attempt=4) == {"attempt": 4}


def test_permanent_failure_always_fails_permanently() -> None:
    with pytest.raises(PermanentTaskError):
        run("demo.permanent_failure", {})


@pytest.mark.parametrize(
    ("attempt", "low", "high"),
    [(1, 1, 2), (2, 2, 4), (3, 4, 8), (5, 16, 32), (6, 30, 60), (7, 30, 60), (50, 30, 60)],
)
def test_retry_delay_is_between_half_and_all_of_the_capped_backoff(
    attempt: int, low: float, high: float
) -> None:
    samples = [retry_delay_seconds(attempt) for _ in range(200)]

    assert all(low <= delay <= high for delay in samples)
    assert max(samples) - min(samples) > 0  # Jitter, not a constant.
    assert retry_delay_seconds(attempt, uniform=lambda a, b: a) == low
    assert retry_delay_seconds(attempt, uniform=lambda a, b: b) == high


def test_retry_delay_rejects_attempt_zero() -> None:
    with pytest.raises(ValueError, match="start at 1"):
        retry_delay_seconds(0)


@pytest.mark.parametrize(
    "value",
    [
        [1],
        "text",
        float("nan"),
        {"x": float("inf")},
        {"x": object()},
        {"x": "\x00"},
        {"x" * 70_000: 1},
    ],
)
def test_unstorable_results_are_rejected(value: object) -> None:
    with pytest.raises(InvalidResult):
        validated_result(value)


def test_valid_results_are_returned_as_plain_json() -> None:
    result = validated_result({"sum": 1.5, "tuple": (1, 2), "text": "é"})

    assert result == {"sum": 1.5, "tuple": [1, 2], "text": "é"}
    json.dumps(result, allow_nan=False)


def claim_for(task_type: str, payload: dict[str, Any], attempt: int = 1) -> ClaimedAttempt:
    now = datetime.now(UTC)
    return ClaimedAttempt(
        job_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
        task_type=task_type,
        payload=payload,
        attempt_number=attempt,
        max_attempts=3,
        worker_id=uuid.uuid4(),
        lease_token=uuid.uuid4(),
        lease_expires_at=now + timedelta(seconds=30),
        deadline_at=now + timedelta(seconds=60),
    )


def test_run_handler_maps_results_and_errors_to_outcomes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancel = threading.Event()

    success = run_handler(claim_for("math.sum", {"values": [1, 2]}), cancel)
    permanent = run_handler(claim_for("demo.permanent_failure", {}), cancel)
    retry = run_handler(claim_for("demo.fail_until_attempt", {"succeed_on_attempt": 2}), cancel)
    invalid_payload = run_handler(claim_for("math.sum", {"values": "1"}), cancel)
    cancel.set()
    cancelled = run_handler(claim_for("demo.sleep", {"seconds": 5}), cancel)

    assert (success.kind, success.result) == ("succeeded", {"sum": 3})
    assert permanent.kind == "permanent_error"
    assert retry.kind == "retryable_error"
    assert (invalid_payload.kind, invalid_payload.error) == (
        "permanent_error",
        "Stored payload failed validation",
    )
    assert cancelled is None

    def broken(*_: object) -> dict[str, Any]:
        raise RuntimeError("SECRET detail from a bug")

    monkeypatch.setitem(
        TASKS,
        "math.sum",
        TASKS["math.sum"].__class__(**{**vars(TASKS["math.sum"]), "handler": broken}),
    )
    unexpected = run_handler(claim_for("math.sum", {"values": [1]}), threading.Event())
    assert unexpected.kind == "retryable_error"
    assert unexpected.error == "Unexpected error: RuntimeError"  # Class only, never the message.


def test_a_result_that_cannot_be_stored_fails_permanently(monkeypatch: pytest.MonkeyPatch) -> None:
    task = TASKS["math.sum"]
    for bad in ([1], {"x": float("nan")}, {"x": "a" * 70_000}):
        monkeypatch.setitem(
            TASKS, "math.sum", task.__class__(**{**vars(task), "handler": lambda *_, bad=bad: bad})
        )

        outcome = run_handler(claim_for("math.sum", {"values": [1]}), threading.Event())

        assert (outcome.kind, outcome.error) == (
            "permanent_error",
            "Handler result was invalid or too large",
        )


@pytest.mark.parametrize(
    ("changes", "owned"),
    [
        ({}, True),
        ({"status": "SUCCEEDED"}, False),
        ({"worker_id": uuid.uuid4()}, False),
        ({"lease_token": uuid.uuid4()}, False),
        ({"lease_expires_at": "past"}, False),
        ({"attempt_deadline_at": "past"}, False),  # Lease still valid: only the deadline fails.
        ({"lease_expires_at": None}, False),
        ({"attempt_deadline_at": None}, False),
    ],
)
def test_ownership_needs_every_condition(changes: dict[str, Any], owned: bool) -> None:
    claim = claim_for("math.sum", {"values": [1]})
    now = datetime.now(UTC)
    job = SimpleNamespace(
        status="RUNNING",
        worker_id=claim.worker_id,
        lease_token=claim.lease_token,
        lease_expires_at=now + timedelta(seconds=10),
        attempt_deadline_at=now + timedelta(seconds=10),
    )
    for name, value in changes.items():
        setattr(job, name, now - timedelta(seconds=1) if value == "past" else value)

    assert owns_attempt(job, claim, now) is owned
