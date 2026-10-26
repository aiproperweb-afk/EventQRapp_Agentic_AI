
from fastapi import APIRouter, HTTPException

from app.graph.conversation.graph import chat_graph
from app.schemas.chat import ChatRequest, ChatResponse

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    """Send a message to the local LLM through LangGraph."""
    try:
        result = chat_graph.invoke({"message": request.message})
        return ChatResponse(response=result["response"])
    except Exception as exc:
        # Avoid exposing internal exception details to API clients.
        raise HTTPException(
            status_code=502,
            detail="The agent could not generate a response.",
        ) from exc
