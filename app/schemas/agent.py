"""Requests and replies of the agent API."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.questions import Question

MESSAGE_MAX_LENGTH = 2000
ANSWERS_MAX = 10

AnswerId = Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,40}$")]
AnswerText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MESSAGE_MAX_LENGTH)]


class AgentMessageRequest(BaseModel):
    """A typed message, answers to the questions asked (by question id), or both."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    message: str | None = Field(default=None, min_length=1, max_length=MESSAGE_MAX_LENGTH)
    answers: dict[AnswerId, AnswerText] | None = Field(
        default=None, min_length=1, max_length=ANSWERS_MAX, description="An option's value or typed text for each question being answered"
    )
    organizer_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{24}$", description="Administrators only: whose event it is")

    @model_validator(mode="after")
    def something_is_said(self) -> "AgentMessageRequest":
        if not (self.message or self.answers):
            raise ValueError("Send a message, answers, or both.")
        return self


class AgentReply(BaseModel):
    """Where a thread stands, in a form a chat screen can show."""

    thread_id: str
    status: Literal[
        "needs_input", "awaiting_approval", "approved", "rejected", "planning_failed", "general_query_handled", "update_event_deferred",
        "manage_sessions_deferred", "max_iterations_reached", "not_permitted", "in_progress", "execution_paused", "completed",
        "completed_with_differences", "execution_stopped", "task_done",
    ]
    reply: str
    intent: str | None = None
    missing_fields: list[str] = Field(default_factory=list, description="Every detail still to be answered")
    questions: list[Question] = Field(default_factory=list, description="The questions to show now, with their options")
    collected: dict[str, str] = Field(default_factory=dict, description="What the user has given so far, readable")
    plan: dict[str, Any] | None = None
    approval: dict[str, Any] | None = Field(default=None, description="The plan version being decided, or decided: approval_id, revision, status")
    event_id: str | None = Field(default=None, description="The event on the platform, once it has confirmed creating it")
    execution: dict[str, Any] | None = Field(
        default=None, description="While and after creating: the steps with their status, the differences found, and whether it was read back"
    )
    error: dict[str, Any] | None = None
    restricted: list[str] = Field(default_factory=list, description="Subjects in the last message the assistant refused")


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant", "system", "tool"]
    content: str


class ThreadSummary(BaseModel):
    thread_id: str
    title: str
    updated_at: datetime
    event_id: str | None = None


class AgentThreadView(AgentReply):
    history: list[HistoryMessage] = Field(default_factory=list)
