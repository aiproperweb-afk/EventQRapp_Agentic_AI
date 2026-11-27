"""The workflow the playbook builds towards (version 2, current business rules), as a graph that can be drawn.

The nodes do nothing: this file only describes the target, so it can be compared with the graph in `app/`.
Used by notebooks/root_workflow_alignment.ipynb and by design/build_documents.py.
"""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph


class _State(TypedDict, total=False):
    route: str


def _step(state: _State) -> dict:
    return {}


def _graph(nodes: list[str], edges: list[tuple[str, str]], branches: dict[str, list[str]]):
    graph = StateGraph(_State)
    for name in nodes:
        graph.add_node(name, _step)
    for source, target in edges:
        graph.add_edge(source, target)
    for source, targets in branches.items():
        graph.add_conditional_edges(source, lambda state, first=targets[0]: first, targets)
    return graph.compile()


def build_target_workflow():
    """Conversation, planning, approval and execution (one approval; creating the event makes it live)."""
    conversation = _graph(
        ["load_thread", "check_policy", "handle_restricted", "detect_intent", "other_request", "apply_answers", "extract_requirements", "match_platform", "suggest_description", "suggest_sessions", "completeness_check", "ask_user"],
        [(START, "load_thread"), ("load_thread", "check_policy"), ("extract_requirements", "match_platform"), ("match_platform", "suggest_description"), ("suggest_description", "suggest_sessions"), ("suggest_sessions", "completeness_check"),
         ("ask_user", "check_policy"), ("handle_restricted", END), ("other_request", END)],
        {
            "check_policy": ["detect_intent", "handle_restricted", "apply_answers", "completeness_check"],
            "apply_answers": ["extract_requirements", "match_platform"],
            "detect_intent": ["extract_requirements", "other_request"],
            "completeness_check": [END, "ask_user"],
        },
    )
    planning = _graph(
        ["read_platform", "validate_requirements", "draft_plan", "validate_plan"],
        [(START, "read_platform"), ("read_platform", "validate_requirements"), ("draft_plan", "validate_plan")],
        {"validate_requirements": ["draft_plan", END], "validate_plan": [END]},
    )
    review = _graph(
        ["open_approval", "ask_decision", "apply_decision"],
        [(START, "open_approval"), ("open_approval", "ask_decision"), ("ask_decision", "apply_decision")],
        {"apply_decision": [END, "ask_decision", "open_approval"]},
    )
    execution = _graph(
        ["create_event", "create_sessions", "verify_event", "report_result"],
        [(START, "create_event"), ("create_event", "create_sessions"), ("create_sessions", "verify_event"), ("report_result", END)],
        {"verify_event": ["report_result"]},
    )
    root = StateGraph(_State)
    root.add_node("conversation", conversation)
    root.add_node("planning", planning)
    root.add_node("review", review)
    root.add_node("execution", execution)
    root.add_edge(START, "conversation")
    root.add_conditional_edges("conversation", lambda state: "planning", ["planning", END])
    # something to put right goes back to the questions
    root.add_conditional_edges("planning", lambda state: "review", ["review", "conversation"])
    # approve: execute; edit: ask what the change leaves open, then plan again; reject: stop
    root.add_conditional_edges("review", lambda state: "execution", ["execution", "conversation", END])
    root.add_edge("execution", END)
    return root.compile()
