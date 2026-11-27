"""Planning subgraph assembly (Phase 5).

Validation (Phase 7) comes before drafting: details the user can put right end the subgraph with `needs_correction`, and the root
graph returns to the conversation. Approval (Phase 8) and execution (Phase 10) are later steps; they attach after validate_plan.
"""

from langgraph.graph import END, START, StateGraph

from app.graph.planning.nodes import (
    draft_plan,
    planning_failed,
    read_platform,
    receive_requirements,
    validate_plan,
    validate_requirements,
)
from app.graph.planning.routing import after_validation, continue_to
from app.graph.state import EventAgentState


def build_planning_graph(checkpointer=None):
    """Build and compile the planning subgraph."""
    graph = StateGraph(EventAgentState)
    graph.add_node("receive_requirements", receive_requirements)
    graph.add_node("read_platform", read_platform)
    graph.add_node("validate_requirements", validate_requirements)
    graph.add_node("draft_plan", draft_plan)
    graph.add_node("validate_plan", validate_plan)
    graph.add_node("planning_failed", planning_failed)

    graph.add_edge(START, "receive_requirements")
    graph.add_conditional_edges("receive_requirements", continue_to("read_platform"), ["read_platform", "planning_failed"])
    graph.add_edge("read_platform", "validate_requirements")
    graph.add_conditional_edges("validate_requirements", after_validation, ["draft_plan", "planning_failed", END])
    graph.add_edge("draft_plan", "validate_plan")
    graph.add_conditional_edges("validate_plan", continue_to(END), [END, "planning_failed"])
    graph.add_edge("planning_failed", END)
    return graph.compile(checkpointer=checkpointer)
