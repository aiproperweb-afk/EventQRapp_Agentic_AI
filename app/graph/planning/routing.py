"""Routing for the planning subgraph: any structured error ends planning safely."""

from collections.abc import Callable

from app.graph.state import EventAgentState


def continue_to(next_node: str) -> Callable[[EventAgentState], str]:
    """Route to `next_node` unless planning has already failed."""

    def route(state: EventAgentState) -> str:
        return "planning_failed" if state.get("planning_error") else next_node

    return route
