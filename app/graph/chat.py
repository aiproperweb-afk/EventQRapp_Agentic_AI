
from typing import TypedDict

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from app.services.llm import get_chat_model


class ChatState(TypedDict):
    """State passed through the minimal chat graph."""

    message: str
    response: str


def respond(state: ChatState) -> dict[str, str]:
    """Generate a response to the user's message."""
    model = get_chat_model()
    result = model.invoke([HumanMessage(content=state["message"])])

    return {"response": str(result.content)}


def build_chat_graph():
    """Build and compile the minimal chat graph."""
    graph = StateGraph(ChatState)

    graph.add_node("respond", respond)
    graph.add_edge(START, "respond")
    graph.add_edge("respond", END)

    return graph.compile()


chat_graph = build_chat_graph()
