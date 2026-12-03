"""Root event-agent graph assembly: conversation, planning once the requirements are complete, the user's decision on the plan, and
the creation of an approved one.

Planning that finds something the user can put right returns to the conversation, which asks about it; so does a change asked for
during review. A turn that starts while an approved plan is still being created goes straight back to it.
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.graph.conversation.graph import build_conversation_graph
from app.graph.conversation.nodes import UNFINISHED
from app.graph.execution.graph import build_execution_graph
from app.graph.manage.graph import build_manage_graph
from app.graph.planning.graph import build_planning_graph
from app.graph.review.graph import build_review_graph
from app.graph.state import EventAgentState
from app.persistence.checkpointer import build_checkpointer
from app.persistence.database import get_mongo_database
from app.persistence.indexes import ensure_indexes

# state keys whose reducer appends: a subgraph hands back only what it added, or the parent would repeat the earlier entries
_APPENDED = ("node_trace", "errors")


def _as_node(subgraph: Any) -> Callable[[EventAgentState], dict[str, Any]]:
    """Run a compiled subgraph as one node of the root graph (its interrupts and checkpoints pass through the parent)."""

    def run(state: EventAgentState) -> dict[str, Any]:
        result = dict(subgraph.invoke(state))
        result.pop("__interrupt__", None)
        for key in _APPENDED:
            if key in result:
                result[key] = result[key][len(state.get(key) or []) :]
        result.pop("worker_results", None)
        return result

    return run


def _after_conversation(state: EventAgentState) -> str:
    if state.get("status") == "manage_requested":
        return "manage"
    return "planning" if state.get("status") == "ready_for_planning" else END


def _after_planning(state: EventAgentState) -> str:
    if state.get("status") == "needs_correction":
        return "conversation"
    return "review" if state.get("status") == "plan_ready" else END


def _after_review(state: EventAgentState) -> str:
    if state.get("status") == "approved":
        return "execution"
    return "conversation" if state.get("status") == "needs_correction" else END


def _after_start(state: EventAgentState) -> str:
    """An approved plan that was not finished (a failed turn, a restart) is dealt with before anything new."""
    return "execution" if (state.get("execution") or {}).get("status") == "due" else "conversation"


def _start_turn(state: EventAgentState) -> dict[str, Any]:
    """A new turn starts with nothing handed back. If the last one stopped after the questions but before a plan (a sign-in that expired,
    a restart), its event is still being made: the details are kept and the new message continues it."""
    stopped = state.get("status") in ("ready_for_planning", "needs_correction", "plan_ready", "awaiting_approval")
    return {"validation": {}, **({"status": UNFINISHED} if stopped else {})}


def build_agent_graph(checkpointer=None):
    """Build and compile the root graph with persistent checkpoint state."""
    graph = StateGraph(EventAgentState)
    graph.add_node("start_turn", _start_turn)
    graph.add_node("conversation", _as_node(build_conversation_graph()))
    graph.add_node("manage", _as_node(build_manage_graph()))
    graph.add_node("planning", _as_node(build_planning_graph()))
    graph.add_node("review", _as_node(build_review_graph()))
    graph.add_node("execution", _as_node(build_execution_graph()))
    graph.add_edge(START, "start_turn")
    graph.add_conditional_edges("start_turn", _after_start, ["conversation", "execution"])
    graph.add_conditional_edges("conversation", _after_conversation, ["planning", "manage", END])
    graph.add_conditional_edges("planning", _after_planning, ["conversation", "review", END])
    graph.add_conditional_edges("review", _after_review, ["conversation", "execution", END])
    graph.add_edge("execution", END)
    graph.add_edge("manage", END)
    return graph.compile(
        checkpointer=(
            build_checkpointer() if checkpointer is None else checkpointer
        )
    )


@lru_cache(maxsize=1)
def get_agent_graph():
    """Build the persistent application graph on first use."""
    checkpointer = build_checkpointer()
    ensure_indexes(get_mongo_database())
    return build_agent_graph(checkpointer=checkpointer)


if __name__ == "__main__":
    graph = build_agent_graph(checkpointer=build_checkpointer())
    print("Root event-agent workflow (Mermaid):\n")
    print(graph.get_graph().draw_mermaid())
