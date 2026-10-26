"""Root event-agent graph assembly."""

from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from app.graph.state import EventAgentState
from app.persistence.checkpointer import build_checkpointer


def initialize(state: EventAgentState) -> dict[str, object]:
    """Initial placeholder node for the event-agent workflow."""
    return {"node_trace": ["initial"]}


def build_agent_graph(checkpointer=None):
    """Build and compile the root graph with persistent checkpoint state."""
    graph = StateGraph(EventAgentState)
    graph.add_node("initial", initialize)
    graph.add_edge(START, "initial")
    graph.add_edge("initial", END)
    return graph.compile(
        checkpointer=(
            build_checkpointer() if checkpointer is None else checkpointer
        )
    )


@lru_cache(maxsize=1)
def get_agent_graph():
    """Build the persistent application graph on first use."""
    return build_agent_graph(checkpointer=build_checkpointer())

if __name__ == "__main__":
    graph = build_agent_graph(checkpointer=build_checkpointer())
    print("Root event-agent workflow (Mermaid):\n")
    print(graph.get_graph().draw_mermaid())
