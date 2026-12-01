"""Execution subgraph assembly (Phase 10): create the event, then its sessions, read them back, and report.

A step that fails pauses with a question (Try again, Stop here); trying again does only what is left. A failure nothing can be done
about, or "Stop here", ends with a report of what is on the platform.
"""

from langgraph.graph import END, START, StateGraph

from app.graph.execution.nodes import (
    apply_resume,
    ask_resume,
    begin_execution,
    create_the_event,
    create_the_sessions,
    stop_execution,
    verify,
)
from app.graph.state import EventAgentState

_NODE = {"create_event": "create_event", "create_sessions": "create_sessions", "verify": "verify", "ask": "ask_resume", "stop": "stop_execution", "end": END}


def _next(state: EventAgentState) -> str:
    return _NODE[state["execution"]["step"]]


def build_execution_graph(checkpointer=None):
    """Build and compile the execution subgraph."""
    graph = StateGraph(EventAgentState)
    graph.add_node("begin_execution", begin_execution)
    graph.add_node("create_event", create_the_event)
    graph.add_node("create_sessions", create_the_sessions)
    graph.add_node("verify", verify)
    graph.add_node("ask_resume", ask_resume)
    graph.add_node("apply_resume", apply_resume)
    graph.add_node("stop_execution", stop_execution)
    graph.add_edge(START, "begin_execution")
    graph.add_conditional_edges("begin_execution", _next, ["create_event", END])
    graph.add_conditional_edges("create_event", _next, ["create_sessions", "ask_resume", "stop_execution"])
    graph.add_conditional_edges("create_sessions", _next, ["verify", "ask_resume", "stop_execution"])
    graph.add_conditional_edges("verify", _next, ["ask_resume", "stop_execution", END])
    graph.add_edge("ask_resume", "apply_resume")
    graph.add_conditional_edges("apply_resume", _next, ["create_event", "ask_resume", "stop_execution"])
    graph.add_edge("stop_execution", END)
    return graph.compile(checkpointer=checkpointer)
