"""Turns graph state into the reply of the agent API. Every sentence shown to the user is written here or by a rule, never by the model."""

from typing import Any

from app.graph.execution.report import render_result
from app.schemas.agent import AgentReply
from app.schemas.execution import Execution
from app.schemas.plan import EventPlan
from app.services.policy import EXISTING_EVENT_TOPICS, refusal

_ONLY = "I can create events, edit, cancel or delete them, add or remove guests, and add and assign staff."
_TEXT = {
    "approved": (
        "You approved version {revision} of this plan. Nothing has been created: creating it needs your sign-in, "
        "so you can create it in the app with these details."
    ),
    "rejected": "I have discarded the plan; nothing was created. To start again, say what event you want to create.",
    "general_query_handled": (
        f"{_ONLY} I am not permitted to handle payments, invoices, passwords or account settings, "
        "but I can tell you the steps for those. To start, say what you want to do, for example \"create an event\" or "
        "\"change the venue of my event\"; I will ask for anything I still need."
    ),
    "not_permitted": "",
    "update_event_deferred": 'Tell me what to change and in which event, for example "change the venue of Soil Summit to Town Hall".',
    "manage_sessions_deferred": refusal(EXISTING_EVENT_TOPICS["manage_sessions_deferred"]),
    "max_iterations_reached": "I could not collect everything needed. Please start again when you have the event's details.",
    "in_progress": "This request is still being worked on.",
}
# how the creation of an approved plan ended: the reply is written from what happened
_ENDED = ("completed", "completed_with_differences", "execution_stopped")
_INTERRUPTED = (
    "Creating your event was interrupted, and some of it may already exist. Send any message to see where it stands; "
    "nothing more is created until you choose."
)
_WAITING = {"approval": "awaiting_approval", "execution": "execution_paused"}


def paused_status(interrupts: list[Any]) -> str:
    """What a paused run is waiting for: a decision on a plan, whether to try creating it again, or answers."""
    value = interrupts[0].value if interrupts else None
    return _WAITING.get(value.get("type"), "needs_input") if isinstance(value, dict) else "needs_input"


def build_reply(thread_id: str, state: dict[str, Any]) -> AgentReply:
    status = state.get("status") or "in_progress"
    interrupts = state.get("__interrupt__") or []
    value = interrupts[0].value if interrupts else {}
    execution = state.get("execution") or {}
    if interrupts:
        status = paused_status(interrupts)
    elif status == "approved" and execution.get("status") == "due":
        status = "execution_paused"  # the turn failed before it could ask
    elif status not in _TEXT and status not in _ENDED and status not in ("planning_failed", "task_done"):
        status = "in_progress"
    error = state.get("planning_error") if status == "planning_failed" else None
    notice = state.get("notice") or ""
    approval = state.get("approval") or {}
    if interrupts:
        text = value.get("question") or "Please give the missing details."  # the question already carries any refusal
    elif status == "execution_paused":
        text = _INTERRUPTED
    elif status in _ENDED:
        text = render_result(EventPlan.model_validate(state["event_plan"]), Execution.model_validate(execution))
    elif status == "planning_failed":
        text = (error or {}).get("message") or "The plan could not be made."
    elif status == "task_done":
        text = "\n\n".join(filter(None, (notice, (state.get("manage") or {}).get("message"))))
    elif status == "not_permitted":
        text = f"{notice}\n\n{_ONLY}"
    elif status == "general_query_handled":
        text = state.get("general_reply") or _TEXT["general_query_handled"]
    else:
        text = _TEXT[status].format(revision=approval.get("revision")) if status == "approved" else _TEXT[status]
        if notice:
            text = f"{notice}\n\n{text}"
    if state.get("privacy_notice"):
        text = f"{state['privacy_notice']}\n\n{text}"
    restricted = list(state.get("restricted") or [])
    if status in EXISTING_EVENT_TOPICS and status != "update_event_deferred":
        restricted = [EXISTING_EVENT_TOPICS[status].key]
    creating = status in _ENDED or status == "execution_paused"
    decided = status in ("approved", "rejected") or creating
    reached = (value.get("execution") if interrupts else execution) if creating else None
    return AgentReply(
        thread_id=thread_id,
        status=status,
        reply=text,
        intent=state.get("intent") if status != "not_permitted" else None,
        missing_fields=value.get("missing_fields") or [],
        questions=value.get("questions") or [],
        collected=value.get("collected") or {},
        plan=value.get("plan") if interrupts and status != "needs_input" else state.get("event_plan") if status == "approved" or creating else None,
        approval=(
            value.get("approval") if status == "awaiting_approval"
            else {k: approval[k] for k in ("approval_id", "revision", "status")} if decided and approval else None
        ),
        event_id=(value.get("event_id") if interrupts else state.get("event_id")) if creating else None,
        execution={k: reached[k] for k in ("steps", "differences", "checked")} if reached else None,
        error=error,
        restricted=restricted,
    )
