"""The allowlist of task types: payload contract, runtime limit and handler.

A handler receives its validated payload, the committed attempt number and an event
that is set when the attempt should stop. It returns a JSON object or raises a
`TaskError`. Handlers touch no files, network or processes.
"""

import hashlib
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, NoReturn

from pydantic import BaseModel, ConfigDict, Field

from taskforge.jobs.context import AttemptCancelled, PermanentTaskError, RetryableTaskError

MAX_TASK_RUNTIME_SECONDS = 120
MAX_TEXT_CHARS = 50_000
MAX_SUM_VALUES = 1_000
MAX_ABS_NUMBER = 10**12
MAX_SLEEP_SECONDS = 30


class Payload(BaseModel):
    # Strict: no coercion, so "5" is not a number and true is not 1.
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


# A union keeps integers as integers, so 1 and 1.0 stay distinct.
_Bounded = Field(ge=-MAX_ABS_NUMBER, le=MAX_ABS_NUMBER)
Number = Annotated[int, _Bounded] | Annotated[float, _Bounded]


class TextPayload(Payload):
    text: str = Field(max_length=MAX_TEXT_CHARS)


class SumPayload(Payload):
    values: list[Number] = Field(min_length=1, max_length=MAX_SUM_VALUES)


class SleepPayload(Payload):
    seconds: (
        Annotated[int, Field(ge=0, le=MAX_SLEEP_SECONDS)]
        | Annotated[float, Field(ge=0, le=MAX_SLEEP_SECONDS)]
    )


class FailUntilAttemptPayload(Payload):
    succeed_on_attempt: int = Field(ge=1, le=10)


class EmptyPayload(Payload):
    pass


def sha256_text(payload: TextPayload, attempt: int, cancel: threading.Event) -> dict[str, Any]:
    return {"sha256": hashlib.sha256(payload.text.encode()).hexdigest()}


def word_count(payload: TextPayload, attempt: int, cancel: threading.Event) -> dict[str, Any]:
    return {"words": len(payload.text.split())}  # Splits on any Unicode whitespace.


def math_sum(payload: SumPayload, attempt: int, cancel: threading.Event) -> dict[str, Any]:
    values = payload.values
    if all(isinstance(value, int) for value in values):
        return {"sum": sum(values)}  # Exact.
    try:
        total = math.fsum(values)
    except OverflowError:
        total = math.inf
    if not math.isfinite(total):
        raise PermanentTaskError("The sum is not a finite number")
    return {"sum": total}


def sleep(payload: SleepPayload, attempt: int, cancel: threading.Event) -> dict[str, Any]:
    end = time.monotonic() + payload.seconds
    while (remaining := end - time.monotonic()) > 0:
        if cancel.wait(min(remaining, 0.25)):  # Short slices keep Ctrl+C responsive on Windows.
            raise AttemptCancelled
    return {"slept_seconds": payload.seconds}


def fail_until_attempt(
    payload: FailUntilAttemptPayload, attempt: int, cancel: threading.Event
) -> dict[str, Any]:
    if attempt < payload.succeed_on_attempt:
        raise RetryableTaskError(f"Deliberate failure on attempt {attempt}")
    return {"attempt": attempt}


def permanent_failure(payload: EmptyPayload, attempt: int, cancel: threading.Event) -> NoReturn:
    raise PermanentTaskError("Deliberate permanent failure")


Handler = Callable[[Any, int, threading.Event], dict[str, Any]]


@dataclass(frozen=True)
class TaskDefinition:
    name: str
    payload_model: type[Payload]
    max_runtime_seconds: int
    contract: str  # Documents the result object.
    handler: Handler

    def __post_init__(self) -> None:
        if not 0 < self.max_runtime_seconds <= MAX_TASK_RUNTIME_SECONDS:
            raise ValueError(f"{self.name}: runtime limit out of range")


TASKS = {
    task.name: task
    for task in (
        TaskDefinition(
            "text.sha256", TextPayload, 60, '{"sha256": hex digest of the UTF-8 text}', sha256_text
        ),
        TaskDefinition(
            "text.word_count", TextPayload, 60, '{"words": whitespace-separated words}', word_count
        ),
        TaskDefinition("math.sum", SumPayload, 60, '{"sum": exact for integers}', math_sum),
        TaskDefinition("demo.sleep", SleepPayload, 60, '{"slept_seconds": seconds}', sleep),
        TaskDefinition(
            "demo.fail_until_attempt",
            FailUntilAttemptPayload,
            60,
            'Retryable error before succeed_on_attempt, then {"attempt": n}',
            fail_until_attempt,
        ),
        TaskDefinition(
            "demo.permanent_failure", EmptyPayload, 60, "Permanent error", permanent_failure
        ),
    )
}
