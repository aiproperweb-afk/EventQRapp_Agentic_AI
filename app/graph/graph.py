"""Root event-agent graph assembly."""

from langgraph.graph import END, START, StateGraph

from app.graph.state import EventAgentState


def initialize(state: EventAgentState) -> dict[str, object]:
    """Initial placeholder node for the event-agent workflow."""
    return {}


def build_agent_graph():
    """Build and compile the minimal root agent graph."""
    graph = StateGraph(EventAgentState)
    graph.add_node("initial", initialize)
    graph.add_edge(START, "initial")
    graph.add_edge("initial", END)
    return graph.compile()


agent_graph = build_agent_graph()

if __name__ == "__main__":
    print("Root event-agent workflow (Mermaid):\n")
    print(agent_graph.get_graph().draw_mermaid())
