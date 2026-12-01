"""The agent's write records for the length of a run, set like the platform and the approval store."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from app.persistence.write_repository import WriteRepository

_current: ContextVar[WriteRepository | None] = ContextVar("lgpsm_writes", default=None)


def current_writes() -> WriteRepository:
    records = _current.get()
    if records is None:
        raise RuntimeError("No write records are set for this run.")
    return records


@contextmanager
def use_writes(records: WriteRepository) -> Iterator[WriteRepository]:
    token = _current.set(records)
    try:
        yield records
    finally:
        _current.reset(token)
