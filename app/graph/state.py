"""Shared state definitions for the agent graphs."""

import operator
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class ChatState(TypedDict):
    """State used by the currently supported conversation graph."""

    message: str
    response: str


def merge_worker_results(
    current: dict[str, Any] | None,
    update: dict[str, Any] | None,
) -> dict[str, Any]:
    """Merge worker outputs by key when parallel branches complete."""
    return {**(current or {}), **(update or {})}


class EventAgentState(TypedDict, total=False):
    """Extensible shared state for event creation and later workflow phases.

    Fields are optional at invocation time so callers can provide only the
    context available at the start of a run. Messages and parallel worker
    outputs/errors have reducers so parallel graph branches can contribute
    updates without overwriting one another.
    """

    thread_id: str
    user_id: str
    messages: Annotated[list[AnyMessage], add_messages]
    user_request: str
    intent: str
    requirements: dict[str, Any]
    missing_fields: list[str]
    event_plan: dict[str, Any]
    worker_results: Annotated[dict[str, Any], merge_worker_results]
    validation: dict[str, Any]
    evaluation: dict[str, Any]
    approval: dict[str, Any]
    event_id: str | None
    execution: dict[str, Any]
    node_trace: list[str]
    errors: Annotated[list[str], operator.add]
    iteration: int
    status: str
