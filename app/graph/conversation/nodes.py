from langchain_core.messages import HumanMessage

from app.graph.state import ChatState
from app.services.llm import get_chat_model


def respond(state: ChatState) -> dict[str, str]:
    """Generate a response to the user's message."""
    result = get_chat_model().invoke([HumanMessage(content=state["message"])])
    return {"response": str(result.content)}
