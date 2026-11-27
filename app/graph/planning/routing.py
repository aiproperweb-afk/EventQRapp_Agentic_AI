"""Routing for the planning subgraph: any structured error ends planning safely."""

from collections.abc import Callable

from langgraph.graph import END

from app.graph.state import EventAgentState


def continue_to(next_node: str) -> Callable[[EventAgentState], str]:
    """Route to `next_node` unless planning has already failed."""

    def route(state: EventAgentState) -> str:
        return "planning_failed" if state.get("planning_error") else next_node

    return route


def after_validation(state: EventAgentState) -> str:
    """Draft the plan, hand the details back to the conversation, or give up."""
    if state.get("planning_error"):
        return "planning_failed"
    return END if state.get("status") == "needs_correction" else "draft_plan"
