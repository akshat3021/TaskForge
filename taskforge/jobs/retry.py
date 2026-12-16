"""Retry backoff, shared by handler failures (2A) and lease recovery (2C)."""

import random
from collections.abc import Callable

BASE_DELAY_SECONDS = 2
MAX_DELAY_SECONDS = 60


def retry_delay_seconds(
    failed_attempt: int, uniform: Callable[[float, float], float] = random.uniform
) -> float:
    """Capped exponential backoff with jitter after attempt number `failed_attempt` (1-based).

    The cap is min(60, 2 * 2**(n - 1)); the delay is drawn from [50%, 100%] of it.
    """
    if failed_attempt < 1:
        raise ValueError("attempt numbers start at 1")
    # Cap the exponent first so a large attempt number cannot build a huge integer.
    capped = min(MAX_DELAY_SECONDS, BASE_DELAY_SECONDS * 2 ** min(failed_attempt - 1, 10))
    return uniform(capped / 2, capped)
