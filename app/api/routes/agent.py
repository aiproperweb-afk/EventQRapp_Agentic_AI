"""The event assistant: start a conversation, answer its questions, and read where it stands.

Identity and role come only from the backend's answer about the caller's token. A thread belongs to one user; anyone else is told it
does not exist.
"""

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from app.api import limits
from app.api.deps import SignedIn, backend_failure, get_agent_service, signed_in
from app.persistence.run_repository import ThreadRunConflictError
from app.schemas.agent import (
    AgentMessageRequest,
    AgentReply,
    AgentThreadView,
    ThreadSummary,
)
from app.services.agent_replies import build_reply
from app.services.agent_service import AgentService
from app.services.platform import BackendPlatform
from app.tools.custom.backend import BackendError
from app.utils.errors import AnswerError, PersistenceUnavailableError

router = APIRouter(prefix="/agent", tags=["Event assistant"])
_NOT_FOUND = "Conversation not found."
Who = Annotated[SignedIn, Depends(signed_in)]
Agent = Annotated[AgentService, Depends(get_agent_service)]
ThreadId = Annotated[str, Path(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]


def turn(service: AgentService, who: SignedIn, thread_id: str, request: AgentMessageRequest) -> AgentReply:
    if request.organizer_id and who.user.role != "ADMIN" and request.organizer_id != who.user.user_id:
        raise HTTPException(403, "You can only create your own events.")
    limits.check_message(who.user.user_id)
    platform = BackendPlatform(who.client, who.user, request.organizer_id if who.user.role == "ADMIN" else None)
    try:
        state = service.invoke(
            {"thread_id": thread_id, "user_id": who.user.user_id, "user_request": request.message or ""},
            platform=platform,
            answers=request.answers,
        )
    except AnswerError as exc:
        raise HTTPException(422 if exc.waiting else 409, str(exc)) from None
    except PermissionError:
        raise HTTPException(404, _NOT_FOUND) from None
    except ThreadRunConflictError:
        raise HTTPException(409, "The previous message is still being worked on.") from None
    except BackendError as exc:
        raise backend_failure(exc) from None
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot save conversations right now.") from None
    return build_reply(thread_id, state)


@router.get("/threads", response_model=list[ThreadSummary])
def list_threads(who: Who, service: Agent) -> list[ThreadSummary]:
    """The signed-in person's own saved conversations, newest first."""
    try:
        return [ThreadSummary(**thread) for thread in service.conversations(who.user.user_id)]
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot read conversations right now.") from None


@router.post("/threads", response_model=AgentReply, status_code=201)
def start_thread(request: AgentMessageRequest, who: Who, service: Agent) -> AgentReply:
    """Start a conversation with its first message."""
    if not request.message or request.answers:
        raise HTTPException(422, "Start a conversation with a message.")
    limits.check_new_conversation(who.user.user_id)
    return turn(service, who, str(uuid4()), request)


def own_state(service: AgentService, who: SignedIn, thread_id: str) -> dict:
    try:
        state = service.read(thread_id, who.user.user_id)
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot read conversations right now.") from None
    if state is None:
        raise HTTPException(404, _NOT_FOUND)
    return state


@router.post("/threads/{thread_id}/messages", response_model=AgentReply)
def continue_thread(request: AgentMessageRequest, thread_id: ThreadId, who: Who, service: Agent) -> AgentReply:
    """Answer the assistant's questions, or make a new request in the same conversation."""
    own_state(service, who, thread_id)
    return turn(service, who, thread_id, request)


@router.get("/threads/{thread_id}", response_model=AgentThreadView)
def read_thread(thread_id: ThreadId, who: Who, service: Agent) -> AgentThreadView:
    """Where the conversation stands, with its messages (for reopening it)."""
    state = own_state(service, who, thread_id)
    reply = build_reply(thread_id, state)
    history = [{"role": m["role"], "content": m["content"]} for m in state.get("history", [])]
    return AgentThreadView(**reply.model_dump(), history=history)


class RenameThreadRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)


@router.patch("/threads/{thread_id}")
def rename_thread(thread_id: ThreadId, body: RenameThreadRequest, who: Who, service: Agent) -> dict[str, str]:
    """Rename one of the signed-in person's saved conversations."""
    clean = " ".join(body.title.split())
    if not clean:
        raise HTTPException(422, "Conversation title cannot be empty.")
    try:
        updated = service.rename_thread(thread_id, who.user.user_id, clean)
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot rename conversations right now.") from None
    if updated is None:
        raise HTTPException(404, _NOT_FOUND)
    return {"thread_id": thread_id, "title": updated}


@router.delete("/threads/{thread_id}", status_code=204)
def delete_thread(thread_id: ThreadId, who: Who, service: Agent) -> None:
    """Delete one of the signed-in person's saved conversations."""
    try:
        deleted = service.delete_thread(thread_id, who.user.user_id)
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot delete conversations right now.") from None
    if not deleted:
        raise HTTPException(404, _NOT_FOUND)
