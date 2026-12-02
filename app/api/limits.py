"""How often one person may use the assistant. Counted per signed-in user in this process: a person cannot flood the model, the agent's
database or the platform with messages. (A deployment with several processes counts in each; put the limit in front of them to share it.)
"""

import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException

from app.core.config import get_settings


class SlidingWindow:
    """At most `limit` events per `seconds` for each key."""

    def __init__(self, limit: Callable[[], int], seconds: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit, self.seconds, self._clock = limit, seconds, clock
        self._seen: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str) -> int:
        """0 when allowed (and counted); otherwise the seconds to wait."""
        now, seen = self._clock(), self._seen[key]
        while seen and now - seen[0] >= self.seconds:
            seen.popleft()
        if len(seen) >= self._limit():
            return max(1, int(self.seconds - (now - seen[0])) + 1)
        seen.append(now)
        return 0

    def reset(self) -> None:
        self._seen.clear()


messages = SlidingWindow(lambda: get_settings().messages_per_minute, 60)
conversations = SlidingWindow(lambda: get_settings().new_conversations_per_hour, 3600)


def _refuse(wait: int, what: str) -> HTTPException:
    return HTTPException(429, f"Too many {what}. Please wait {wait} second{'s' if wait != 1 else ''} and try again.", {"Retry-After": str(wait)})


def check_message(user_id: str) -> None:
    if wait := messages.hit(user_id):
        raise _refuse(wait, "messages")


def check_new_conversation(user_id: str) -> None:
    if wait := conversations.hit(user_id):
        raise _refuse(wait, "new conversations")


def reset() -> None:
    messages.reset()
    conversations.reset()
