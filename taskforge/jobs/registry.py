"""The allowlist of task types: payload contract and server-controlled runtime limit.

Phase 1B only validates. Execution contracts below bind the Phase 2A handlers.
"""

from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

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


@dataclass(frozen=True)
class TaskDefinition:
    name: str
    payload_model: type[Payload]
    max_runtime_seconds: int
    contract: str

    def __post_init__(self) -> None:
        if not 0 < self.max_runtime_seconds <= MAX_TASK_RUNTIME_SECONDS:
            raise ValueError(f"{self.name}: runtime limit out of range")


TASKS = {
    task.name: task
    for task in (
        TaskDefinition(
            "text.sha256", TextPayload, 60, "Return the SHA-256 hex digest of the UTF-8 text."
        ),
        TaskDefinition(
            "text.word_count", TextPayload, 60, "Return the count of whitespace-separated words."
        ),
        TaskDefinition("math.sum", SumPayload, 60, "Return the sum of the numbers."),
        TaskDefinition(
            "demo.sleep", SleepPayload, 60, "Sleep for the given seconds, then succeed."
        ),
        TaskDefinition(
            "demo.fail_until_attempt",
            FailUntilAttemptPayload,
            60,
            "Fail retryably on attempts before succeed_on_attempt, then succeed.",
        ),
        TaskDefinition("demo.permanent_failure", EmptyPayload, 60, "Always fail permanently."),
    )
}
