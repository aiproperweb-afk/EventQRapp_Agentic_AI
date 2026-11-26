"""Requests and replies of the agent API."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MESSAGE_MAX_LENGTH = 2000


class AgentMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=MESSAGE_MAX_LENGTH)
    organizer_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{24}$", description="Administrators only: whose event it is")


class AgentReply(BaseModel):
    """Where a thread stands, in a form a chat screen can show."""

    thread_id: str
    status: Literal[
        "needs_input", "plan_ready", "planning_failed", "general_query_handled", "update_event_deferred",
        "manage_sessions_deferred", "max_iterations_reached", "not_permitted", "in_progress",
    ]
    reply: str
    intent: str | None = None
    missing_fields: list[str] = Field(default_factory=list)
    questions: dict[str, str] = Field(default_factory=dict)
    plan: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    restricted: list[str] = Field(default_factory=list, description="Subjects in the last message the assistant refused")


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant", "system", "tool"]
    content: str


class AgentThreadView(AgentReply):
    history: list[HistoryMessage] = Field(default_factory=list)
