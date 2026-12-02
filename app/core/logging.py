"""Structured logs: one JSON object per line, with the thread, run, node or tool, how long it took and how it ended.

Never logged: tokens, passwords, what a person typed, or the details of an event. A field that is named like a secret is dropped, and
long values are cut. Paths are logged with their ids replaced, so one line stands for every event.
"""

import json
import logging
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

_context: ContextVar[dict[str, str] | None] = ContextVar("lgpsm_log_context", default=None)
_SECRET = re.compile(r"token|authorization|password|secret|key|cookie|message|text|content|plan", re.IGNORECASE)
_ID = re.compile(r"[0-9a-fA-F]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_RESERVED = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}
MAX_VALUE = 200


def path_shape(path: str) -> str:
    """A request path with its ids replaced: /api/v1/events/:id/sessions"""
    return _ID.sub(":id", path.split("?")[0])


def clean(fields: dict[str, Any]) -> dict[str, Any]:
    """The fields that may be logged: nothing named like a secret or like what a person wrote, and nothing long."""
    kept: dict[str, Any] = {}
    for name, value in fields.items():
        if _SECRET.search(name):
            continue
        kept[name] = value[:MAX_VALUE] if isinstance(value, str) else value
    return kept


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {"time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"), "level": record.levelname.lower(), "event": record.getMessage(), "logger": record.name}
        line.update(_context.get() or {})
        line.update(clean({k: v for k, v in record.__dict__.items() if k not in _RESERVED}))
        if record.exc_info and record.exc_info[0]:
            # the kind of failure, never its text (which may hold what was typed)
            line["error"] = record.exc_info[0].__name__
        return json.dumps(line, default=str, ensure_ascii=False)


def configure_logging(level: str = "INFO") -> None:
    """JSON lines on standard output for the application's own loggers."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("app")
    root.handlers = [handler]
    root.setLevel(level.upper())
    root.propagate = False


@contextmanager
def log_context(**fields: str) -> Iterator[None]:
    """Everything logged inside carries these fields (the thread and the run)."""
    token = _context.set({**(_context.get() or {}), **{k: str(v) for k, v in fields.items()}})
    try:
        yield
    finally:
        _context.reset(token)


def log_event(logger: logging.Logger, event: str, *, level: int = logging.INFO, **fields: Any) -> None:
    logger.log(level, event, extra=clean(fields))


class NodeLogger(BaseCallbackHandler):
    """A line for every graph node that runs: its name, how long it took and whether it finished or failed."""

    def __init__(self) -> None:
        self._started: dict[UUID, tuple[str, float]] = {}
        self.log = logging.getLogger("app.graph")

    def on_chain_start(self, serialized: dict[str, Any] | None, inputs: Any, *, run_id: UUID, metadata: dict[str, Any] | None = None, name: str | None = None, **_: Any) -> None:
        node = (metadata or {}).get("langgraph_node")
        if node and name == node:
            self._started[run_id] = (node, time.perf_counter())

    def _done(self, run_id: UUID, outcome: str) -> None:
        started = self._started.pop(run_id, None)
        if started:
            log_event(self.log, "node", node=started[0], duration_ms=round((time.perf_counter() - started[1]) * 1000), outcome=outcome)

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **_: Any) -> None:
        self._done(run_id, "ok")

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **_: Any) -> None:
        # a node that pauses to ask a question is not a failure
        self._done(run_id, "paused" if type(error).__name__ == "GraphInterrupt" else "error")
