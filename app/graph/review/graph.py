"""Review subgraph assembly (Phase 8): record the plan, ask for a decision, act on it.

An approved or rejected plan ends here (the root graph then carries out an approved one). A change ends with `needs_correction`, and the root graph returns to the
conversation; the new version comes back for its own approval.
"""

from langgraph.graph import END, START, StateGraph

from app.graph.review.nodes import apply_decision, ask_decision, open_approval
from app.graph.state import EventAgentState


def _after_decision(state: EventAgentState) -> str:
    if state.get("status") != "awaiting_approval":
        return END
    return "open_approval" if (state.get("review") or {}).get("step") == "open" else "ask_decision"


def build_review_graph(checkpointer=None):
    """Build and compile the review subgraph."""
    graph = StateGraph(EventAgentState)
    graph.add_node("open_approval", open_approval)
    graph.add_node("ask_decision", ask_decision)
    graph.add_node("apply_decision", apply_decision)
    graph.add_edge(START, "open_approval")
    graph.add_edge("open_approval", "ask_decision")
    graph.add_edge("ask_decision", "apply_decision")
    graph.add_conditional_edges("apply_decision", _after_decision, ["ask_decision", "open_approval", END])
    return graph.compile(checkpointer=checkpointer)
