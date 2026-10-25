
from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """Request body for the chat endpoint."""

    message: str = Field(min_length=1, max_length=10_000)


class ChatResponse(BaseModel):
    """Response body returned by the chat endpoint."""

    response: str
