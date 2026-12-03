"""Conversation subgraph assembly for Phase 4."""

from langgraph.graph import END, START, StateGraph

from app.graph.conversation.nodes import (
    apply_answers,
    ask_user,
    check_policy,
    completeness_check,
    detect_intent,
    extract_requirements,
    hand_to_manage,
    handle_general_query,
    handle_manage_sessions,
    handle_max_iterations,
    handle_restricted,
    handle_stop,
    handle_update_event,
    load_thread,
    match_platform,
    planning_placeholder,
    respond,
    suggest_description,
    suggest_sessions,
    take_back,
)
from app.graph.conversation.routing import (
    route_after_answers,
    route_by_completeness,
    route_by_entry,
    route_by_intent,
    route_by_policy,
)
from app.graph.state import ChatState, EventAgentState


def build_conversation_graph(checkpointer=None):
    """Build and compile the Phase 4 Conversation Subgraph."""
    graph = StateGraph(EventAgentState)

    # Core nodes
    graph.add_node("load_thread", load_thread)
    graph.add_node("check_policy", check_policy)
    graph.add_node("handle_restricted", handle_restricted)
    graph.add_node("handle_stop", handle_stop)
    graph.add_node("detect_intent", detect_intent)
    graph.add_node("apply_answers", apply_answers)
    graph.add_node("extract_requirements", extract_requirements)
    graph.add_node("match_platform", match_platform)
    graph.add_node("suggest_description", suggest_description)
    graph.add_node("suggest_sessions", suggest_sessions)
    graph.add_node("take_back", take_back)
    graph.add_node("completeness_check", completeness_check)
    graph.add_node("ask_user", ask_user)

    # Intent placeholders
    graph.add_node("handle_general_query", handle_general_query)
    graph.add_node("handle_update_event", handle_update_event)
    graph.add_node("hand_to_manage", hand_to_manage)
    graph.add_node("handle_manage_sessions", handle_manage_sessions)

    # Boundary and safety nodes
    graph.add_node("planning_placeholder", planning_placeholder)
    graph.add_node("handle_max_iterations", handle_max_iterations)

    # Edges
    graph.add_conditional_edges(START, route_by_entry, ["load_thread", "take_back"])
    # details planning handed back go straight to matching and asking
    graph.add_edge("take_back", "match_platform")
    graph.add_edge("load_thread", "check_policy")
    graph.add_conditional_edges(
        "check_policy", route_by_policy, ["detect_intent", "handle_restricted", "handle_stop", "apply_answers", "completeness_check"]
    )
    # what is left of a reply after its answers are taken is read like any message
    graph.add_conditional_edges("apply_answers", route_after_answers, ["extract_requirements", "match_platform"])
    graph.add_edge("handle_restricted", END)
    graph.add_edge("handle_stop", END)

    # Intent routing
    graph.add_conditional_edges(
        "detect_intent",
        route_by_intent,
        {
            "extract_requirements": "extract_requirements",
            "handle_update_event": "handle_update_event",
            "hand_to_manage": "hand_to_manage",
            "handle_manage_sessions": "handle_manage_sessions",
            "handle_general_query": "handle_general_query",
        },
    )

    # Creation flow: extraction -> platform matching -> asked-for suggestions -> completeness
    graph.add_edge("extract_requirements", "match_platform")
    graph.add_edge("match_platform", "suggest_description")
    graph.add_edge("suggest_description", "suggest_sessions")
    graph.add_edge("suggest_sessions", "completeness_check")

    # Completeness routing: loop or transition to planning placeholder
    graph.add_conditional_edges(
        "completeness_check",
        route_by_completeness,
        {
            "planning_placeholder": "planning_placeholder",
            "ask_user": "ask_user",
            "handle_max_iterations": "handle_max_iterations",
        },
    )

    # Clarification loop: every answer is checked against the policy before it is read
    graph.add_edge("ask_user", "check_policy")

    # Terminations
    graph.add_edge("planning_placeholder", END)
    graph.add_edge("handle_general_query", END)
    graph.add_edge("handle_update_event", END)
    graph.add_edge("hand_to_manage", END)
    graph.add_edge("handle_manage_sessions", END)
    graph.add_edge("handle_max_iterations", END)

    return graph.compile(checkpointer=checkpointer)


# -------------------------------------------------------------------------
# Backward Compatibility: legacy chat graph for /api/chat endpoint
# -------------------------------------------------------------------------
def build_chat_graph():
    """Build and compile the existing minimal chat graph."""
    graph = StateGraph(ChatState)
    graph.add_node("respond", respond)
    graph.add_edge(START, "respond")
    graph.add_edge("respond", END)
    return graph.compile()


chat_graph = build_chat_graph()
