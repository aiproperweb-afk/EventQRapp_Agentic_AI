"""The turn being run. A reply is stamped with its turn, so that one replayed after a failed turn is recognised as old.

LangGraph resumes a run that failed halfway from where it stopped, with the reply it had already taken; the newer reply waits for the
next question. For an approval that would mean acting on a decision the user has since moved on from.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[str | None] = ContextVar("lgpsm_turn", default=None)


def current_turn() -> str | None:
    return _current.get()


@contextmanager
def use_turn(turn_id: str | None) -> Iterator[None]:
    token = _current.set(turn_id)
    try:
        yield
    finally:
        _current.reset(token)
