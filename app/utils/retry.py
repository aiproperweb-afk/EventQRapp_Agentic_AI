"""Bounded retries for transient failures."""

import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")


def call_with_retries(
    action: Callable[[], T],
    *,
    is_transient: Callable[[Exception], bool],
    attempts: int = 3,
    first_delay: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run `action`, trying again only after a failure that `is_transient` accepts. The last failure is raised."""
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except Exception as exc:
            if attempt == attempts or not is_transient(exc):
                raise
            sleep(first_delay * 2 ** (attempt - 1))
    raise AssertionError("unreachable")
