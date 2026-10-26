from langgraph.graph import END, START, StateGraph

from app.graph.conversation.nodes import respond
from app.graph.state import ChatState


def build_chat_graph():
    """Build and compile the existing minimal chat graph."""
    graph = StateGraph(ChatState)

    graph.add_node("respond", respond)
    graph.add_edge(START, "respond")
    graph.add_edge("respond", END)

    return graph.compile()


chat_graph = build_chat_graph()
