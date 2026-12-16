"""Request validation, normalization and fingerprints."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from taskforge.jobs.errors import RequestRejected
from taskforge.jobs.registry import MAX_TASK_RUNTIME_SECONDS, TASKS, TaskDefinition, TextPayload
from taskforge.jobs.submission import Submission, parse_submission

ALL = frozenset(TASKS)


def parse(payload: Any = None, task_type: str = "math.sum", **fields: Any) -> Submission:
    body = {"task_type": task_type, "payload": payload or {"values": [1, 2]}} | fields
    return parse_submission(json.dumps(body).encode(), ALL)


def rejection(body: bytes, enabled: frozenset[str] = ALL) -> RequestRejected:
    with pytest.raises(RequestRejected) as error:
        parse_submission(body, enabled)
    return error.value


@pytest.mark.parametrize(
    ("task_type", "payload"),
    [
        ("text.sha256", {"text": "Hello TaskForge"}),
        ("text.word_count", {"text": ""}),
        ("math.sum", {"values": [1, -2.5]}),
        ("demo.sleep", {"seconds": 30}),
        ("demo.fail_until_attempt", {"succeed_on_attempt": 3}),
        ("demo.permanent_failure", {}),
    ],
)
def test_accepts_each_registered_task(task_type: str, payload: dict[str, Any]) -> None:
    body = {"task_type": task_type, "payload": payload}

    submission = parse_submission(json.dumps(body).encode(), ALL)

    assert (submission.payload, submission.priority, submission.max_attempts) == (payload, 5, 3)
    assert submission.scheduled_at is None


@pytest.mark.parametrize(
    ("task_type", "payload"),
    [
        ("text.sha256", {}),
        ("text.sha256", {"text": 1}),
        ("text.sha256", {"text": "a", "path": "/etc/passwd"}),
        ("text.sha256", {"text": "a" * 50_001}),
        ("math.sum", {"values": []}),
        ("math.sum", {"values": [1] * 1001}),
        ("math.sum", {"values": ["1"]}),
        ("math.sum", {"values": [True]}),
        ("math.sum", {"values": [10**13]}),
        ("demo.sleep", {"seconds": -1}),
        ("demo.sleep", {"seconds": 30.5}),
        ("demo.fail_until_attempt", {"succeed_on_attempt": 0}),
        ("demo.fail_until_attempt", {"succeed_on_attempt": 1.0}),
        ("demo.permanent_failure", {"command": "rm"}),
    ],
)
def test_rejects_payloads_outside_the_task_contract(
    task_type: str, payload: dict[str, Any]
) -> None:
    body = json.dumps({"task_type": task_type, "payload": payload}).encode()

    assert rejection(body).status_code == 422


@pytest.mark.parametrize(
    "fields",
    [
        {"priority": -1},
        {"priority": 10},
        {"priority": "5"},
        {"priority": None},
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"max_attempts": True},
        {"scheduled_at": "2027-01-01T10:00:00"},
        {"scheduled_at": "tomorrow"},
        {"scheduled_at": 1800000000},
        {"scheduled_at": "9999-12-31T23:59:59-01:00"},
        {"project_id": "00000000-0000-4000-8000-000000000001"},
    ],
)
def test_rejects_invalid_envelope_fields(fields: dict[str, Any]) -> None:
    body = {"task_type": "math.sum", "payload": {"values": [1]}} | fields

    assert rejection(json.dumps(body).encode()).status_code == 422


def test_schedule_horizon_is_bounded() -> None:
    too_far = (datetime.now(UTC) + timedelta(days=366)).isoformat()

    with pytest.raises(RequestRejected, match="invalid_request"):
        parse(scheduled_at=too_far)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"\xff",
        b'{"task_type": "math.sum", "payload": {"values": [NaN]}}',
        b'{"task_type": "math.sum", "payload": {"values": [Infinity]}}',
        b'{"task_type": "math.sum", "payload": {"values": [1e999]}}',
        b'{"task_type": "math.sum", "priority": 1, "priority": 9, "payload": {"values": [1]}}',
        b'{"task_type": "text.sha256", "payload": {"text": "a\\u0000b"}}',
        b'{"task_type": "text.sha256", "payload": {"text": "\\ud800"}}',
        b"[" * 100_000,
    ],
)
def test_rejects_unsafe_json(body: bytes) -> None:
    error = rejection(body)

    assert (error.status_code, error.code) == (400, "invalid_json")


def test_rejects_non_object_payload_and_oversized_payload() -> None:
    assert rejection(b'{"task_type": "math.sum", "payload": [1]}').status_code == 422
    # 40,000 two-byte characters satisfy the text limit but exceed 64 KiB of UTF-8.
    body = json.dumps(
        {"task_type": "text.sha256", "payload": {"text": "é" * 40_000}}, ensure_ascii=False
    ).encode()
    assert rejection(body).code == "payload_too_large"


def test_rejects_unknown_and_disabled_tasks() -> None:
    body = b'{"task_type": "math.sum", "payload": {"values": [1]}}'

    assert rejection(body.replace(b"math.sum", b"os.system")).code == "unknown_task_type"
    assert rejection(body, frozenset({"text.sha256"})).code == "task_not_enabled"


def test_validation_errors_do_not_echo_values() -> None:
    error = rejection(b'{"task_type": "math.sum", "payload": {"values": ["S3CRET"]}}')

    assert "S3CRET" not in json.dumps(error.fields)
    assert error.fields and error.fields[0]["field"].startswith("payload.values")


def test_equivalent_requests_have_the_same_fingerprint() -> None:
    explicit = parse(priority=5, max_attempts=3, scheduled_at=None)
    reordered = parse_submission(b'{ "payload": {"values": [1, 2]}, "task_type": "math.sum" }', ALL)
    utc = parse(scheduled_at="2027-01-01T10:00:00Z")
    offset = parse(scheduled_at="2027-01-01T15:30:00+05:30")

    assert parse().fingerprint == explicit.fingerprint == reordered.fingerprint
    assert utc.fingerprint == offset.fingerprint
    assert offset.scheduled_at == datetime(2027, 1, 1, 10, tzinfo=UTC)


@pytest.mark.parametrize(
    "changed",
    [
        {"payload": {"values": [2, 1]}},
        {"payload": {"values": [1.0, 2]}},
        {"priority": 6},
        {"max_attempts": 4},
        {"scheduled_at": "2027-01-01T10:00:00Z"},
    ],
)
def test_meaningful_differences_change_the_fingerprint(changed: dict[str, Any]) -> None:
    assert parse(**changed).fingerprint != parse().fingerprint


def test_runtime_limits_are_server_controlled_and_capped() -> None:
    assert all(0 < task.max_runtime_seconds <= MAX_TASK_RUNTIME_SECONDS for task in TASKS.values())
    with pytest.raises(ValueError, match="runtime"):
        TaskDefinition("x", TextPayload, MAX_TASK_RUNTIME_SECONDS + 1, "too long", lambda *_: {})


def test_text_that_only_spells_out_an_escape_is_accepted() -> None:
    literal = "\\u0000"  # Six ordinary characters, not U+0000.

    assert parse({"text": literal}, task_type="text.sha256").payload == {"text": literal}
