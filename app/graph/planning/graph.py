"""Planning subgraph assembly (Phase 5).

Further validation and session suggestions (Phase 7), approval (Phase 8) and execution (Phase 10) are later steps; they attach
after validate_plan.
"""

from langgraph.graph import END, START, StateGraph

from app.graph.planning.nodes import (
    draft_plan,
    planning_failed,
    read_platform,
    receive_requirements,
    refine_plan,
    validate_plan,
)
from app.graph.planning.routing import continue_to
from app.graph.state import EventAgentState


def build_planning_graph(checkpointer=None):
    """Build and compile the planning subgraph."""
    graph = StateGraph(EventAgentState)
    graph.add_node("receive_requirements", receive_requirements)
    graph.add_node("read_platform", read_platform)
    graph.add_node("draft_plan", draft_plan)
    graph.add_node("refine_plan", refine_plan)
    graph.add_node("validate_plan", validate_plan)
    graph.add_node("planning_failed", planning_failed)

    graph.add_edge(START, "receive_requirements")
    graph.add_conditional_edges("receive_requirements", continue_to("read_platform"), ["read_platform", "planning_failed"])
    graph.add_edge("read_platform", "draft_plan")
    graph.add_edge("draft_plan", "refine_plan")
    graph.add_edge("refine_plan", "validate_plan")
    graph.add_conditional_edges("validate_plan", continue_to(END), [END, "planning_failed"])
    graph.add_edge("planning_failed", END)
    return graph.compile(checkpointer=checkpointer)
