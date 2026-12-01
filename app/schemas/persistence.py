"""Typed records stored by agent persistence repositories."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class AgentThread(BaseModel):
    """A conversation thread and its owning user."""

    thread_id: str
    user_id: str
    status: Literal["active", "completed", "archived"] = "active"
    event_id: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AgentMessage(BaseModel):
    """A persisted message belonging to a conversation thread."""

    message_id: str = Field(default_factory=lambda: str(uuid4()))
    thread_id: str
    content: str
    role: Literal["system", "user", "assistant", "tool"]
    timestamp: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentRun(BaseModel):
    """Execution metadata for one invocation of an agent graph."""

    run_id: str = Field(default_factory=lambda: str(uuid4()))
    thread_id: str
    # "waiting": the run stopped to ask the user something and continues in a later run
    status: Literal["running", "waiting", "completed", "failed"] = "running"
    node_trace: list[str] = Field(default_factory=list)
    usage: dict[str, Any] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class AgentApproval(BaseModel):
    """An approval request and its associated plan or publish snapshot."""

    approval_id: str = Field(default_factory=lambda: str(uuid4()))
    thread_id: str
    approval_type: Literal["PLAN", "PUBLISH"]
    snapshot: dict[str, Any]
    # whose plan it is, which version of it on the thread, and a fingerprint of its exact content
    user_id: str = ""
    revision: int = 1
    digest: str = ""
    status: Literal["pending", "approved", "rejected", "superseded"] = "pending"
    decider: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)
    decided_at: datetime | None = None


class AgentWrite(BaseModel):
    """One thing the agent set out to create on the platform for an approved plan, and how that went."""

    # one record per thing to create, so that it is created once
    key: str
    approval_id: str
    thread_id: str
    user_id: str
    kind: Literal["EVENT", "SESSION"]
    # a session's place in the plan
    index: int | None = None
    # "started": it may or may not exist; "done": it exists; "refused": the platform said no and nothing was made
    status: Literal["started", "done", "refused"] = "started"
    result_id: str | None = None
    # how many times it was set out to be sent
    attempts: int = 0
    first_attempt_at: datetime
    last_attempt_at: datetime
