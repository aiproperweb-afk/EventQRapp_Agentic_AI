"""The turn being run. A reply is stamped with its turn, so that one replayed after a failed turn is recognised as old.

LangGraph resumes a run that failed halfway from where it stopped, with the reply it had already taken; the newer reply waits for the
next question. For an approval that would mean acting on a decision the user has since moved on from.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_current: ContextVar[str | None] = ContextVar("lgpsm_turn", default=None)
_hold: ContextVar[Callable[[], None] | None] = ContextVar("lgpsm_turn_hold", default=None)


def current_turn() -> str | None:
    return _current.get()


def renew_hold() -> None:
    """Keep this turn's hold on its thread, which lapses after a while: long work calls this between its steps.

    Raises when another turn has taken the thread over in the meantime.
    """
    if renew := _hold.get():
        renew()


@contextmanager
def use_turn(turn_id: str | None, renew: Callable[[], None] | None = None) -> Iterator[None]:
    token, held = _current.set(turn_id), _hold.set(renew)
    try:
        yield
    finally:
        _current.reset(token)
        _hold.reset(held)
