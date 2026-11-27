"""Deciding on a plan by its approval id: the id names one exact version, so an old or repeated decision is refused.

The same decision can be sent as an answer to the question on the thread; both run the same workflow. An approval belongs to one user,
and anyone else is told it does not exist.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path

from app.api.deps import SignedIn
from app.api.routes.agent import Agent, Who, own_state, turn
from app.schemas.agent import AgentMessageRequest, AgentReply
from app.schemas.approval import ApprovalView, Decision, DecisionRequest
from app.services.agent_service import AgentService
from app.utils.errors import PersistenceUnavailableError

router = APIRouter(prefix="/agent/approvals", tags=["Event assistant"])
_NOT_FOUND = "Approval not found."
_OVER = "That decision is for an earlier version of the plan, or was already made."
ApprovalId = Annotated[str, Path(pattern=r"^[0-9a-f-]{36}$")]


def _own_record(service: AgentService, who: SignedIn, identifier: str) -> dict[str, Any]:
    try:
        record = service.approvals.get(identifier)
    except Exception as exc:  # the database: nothing about it is said to the caller
        raise HTTPException(503, "The event assistant cannot read approvals right now.") from exc
    if record is None or record["user_id"] != who.user.user_id:
        raise HTTPException(404, _NOT_FOUND)
    return record


@router.get("/{approval_id}", response_model=ApprovalView)
def read_approval(approval_id: ApprovalId, who: Who, service: Agent) -> ApprovalView:
    """One plan version and what was decided about it."""
    record = _own_record(service, who, approval_id)
    return ApprovalView(**{k: record[k] for k in ("approval_id", "thread_id", "revision", "status")}, plan=record["snapshot"])


@router.post("/{approval_id}", response_model=AgentReply)
def decide(approval_id: ApprovalId, request: DecisionRequest, who: Who, service: Agent) -> AgentReply:
    """Approve, edit or reject this exact version."""
    record = _own_record(service, who, approval_id)
    thread_id = record["thread_id"]
    try:
        asked = (own_state(service, who, thread_id).get("__interrupt__") or [None])[0]
    except PersistenceUnavailableError:
        raise HTTPException(503, "The event assistant cannot read conversations right now.") from None
    waiting_for = ((asked.value.get("approval") or {}).get("approval_id") if asked else None)
    if waiting_for != approval_id:
        raise HTTPException(409, _OVER)
    question = asked.value["questions"][0]["id"]
    value = f"{request.decision}:{approval_id}"
    if question != "approval":
        # the thread is asking what to change: approving and rejecting start from the plan itself
        if request.decision != Decision.EDIT or not request.change:
            raise HTTPException(409, "The plan is being changed. Say what to change, or go back to the plan first.")
        return turn(service, who, thread_id, AgentMessageRequest(message=request.change))
    return turn(service, who, thread_id, AgentMessageRequest(answers={question: value}, message=request.change))
