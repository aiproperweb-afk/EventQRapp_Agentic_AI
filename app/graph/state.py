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
    """Merge worker outputs by key when parallel branches complete.

    Two different results for the same key are a conflict and are never silently overwritten. An update of None starts over.
    """
    if update is None:
        return {}
    merged = dict(current or {})
    for key, value in update.items():
        if key in merged and merged[key] != value:
            raise ValueError(f"Conflicting worker results for {key!r}")
        merged[key] = value
    return merged


class EventAgentState(TypedDict, total=False):
    """Extensible shared state for event creation and later workflow phases.

    Fields are optional at invocation time so callers can provide only the
    context available at the start of a run. Messages, the node trace, errors
    and worker outputs have reducers: a node returns only what it adds, and
    parallel graph branches never overwrite one another.
    """

    thread_id: str
    user_id: str
    messages: Annotated[list[AnyMessage], add_messages]
    user_request: str
    intent: str
    requirements: dict[str, Any]
    missing_fields: list[str]
    clarifications: dict[str, str]
    platform_problems: dict[str, str]
    # what this turn asked for that the assistant refuses: the reply to show, the subjects, and whether nothing else was asked
    notice: str
    restricted: list[str]
    restricted_only: bool
    platform: dict[str, Any]
    event_plan: dict[str, Any] | None
    planning_error: dict[str, Any] | None
    worker_results: Annotated[dict[str, Any], merge_worker_results]
    validation: dict[str, Any]
    evaluation: dict[str, Any]
    approval: dict[str, Any]
    event_id: str | None
    execution: dict[str, Any]
    node_trace: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
    iteration: int
    status: str
