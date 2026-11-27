"""Turns graph state into the reply of the agent API. Every sentence shown to the user is written here or by a rule, never by the model."""

from typing import Any

from app.schemas.agent import AgentReply
from app.services.policy import EXISTING_EVENT_TOPICS, refusal

_ONLY = "I can help you create a new event."
_TEXT = {
    "approved": (
        "You approved version {revision} of this plan. Nothing has been created yet: creating the event from here is not available yet, "
        "so you can create it in the app with these details."
    ),
    "rejected": "I have discarded the plan; nothing was created. To start again, say what event you want to create.",
    "general_query_handled": (
        f"{_ONLY} I am not permitted to handle payments, passwords, personal data, or changes to existing events and accounts, "
        "but I can tell you the steps for those. To start, say you want to create an event; add any details you already know, "
        "and I will ask for the rest."
    ),
    "not_permitted": "",
    "update_event_deferred": refusal(EXISTING_EVENT_TOPICS["update_event_deferred"]),
    "manage_sessions_deferred": refusal(EXISTING_EVENT_TOPICS["manage_sessions_deferred"]),
    "max_iterations_reached": "I could not collect everything needed. Please start again when you have the event's details.",
    "in_progress": "This request is still being worked on.",
}


def paused_status(interrupts: list[Any]) -> str:
    """What a paused run is waiting for: a decision on a plan, or answers."""
    value = interrupts[0].value if interrupts else None
    return "awaiting_approval" if isinstance(value, dict) and value.get("type") == "approval" else "needs_input"


def build_reply(thread_id: str, state: dict[str, Any]) -> AgentReply:
    status = state.get("status") or "in_progress"
    interrupts = state.get("__interrupt__") or []
    value = interrupts[0].value if interrupts else {}
    if interrupts:
        status = paused_status(interrupts)
    elif status not in _TEXT and status != "planning_failed":
        status = "in_progress"
    error = state.get("planning_error") if status == "planning_failed" else None
    notice = state.get("notice") or ""
    approval = state.get("approval") or {}
    if status in ("needs_input", "awaiting_approval"):
        text = value.get("question") or "Please give the missing details."  # the question already carries any refusal
    elif status == "planning_failed":
        text = (error or {}).get("message") or "The plan could not be made."
    elif status == "not_permitted":
        text = f"{notice}\n\n{_ONLY}"
    else:
        text = _TEXT[status].format(revision=approval.get("revision")) if status == "approved" else _TEXT[status]
        if notice and status != "general_query_handled":
            text = f"{notice}\n\n{text}"
    if state.get("privacy_notice"):
        text = f"{state['privacy_notice']}\n\n{text}"
    restricted = list(state.get("restricted") or [])
    if status in EXISTING_EVENT_TOPICS:
        restricted = [EXISTING_EVENT_TOPICS[status].key]
    return AgentReply(
        thread_id=thread_id,
        status=status,
        reply=text,
        intent=state.get("intent") if status != "not_permitted" else None,
        missing_fields=value.get("missing_fields") or [],
        questions=value.get("questions") or [],
        collected=value.get("collected") or {},
        plan=value.get("plan") if status == "awaiting_approval" else state.get("event_plan") if status == "approved" else None,
        approval=(
            value.get("approval") if status == "awaiting_approval"
            else {k: approval[k] for k in ("approval_id", "revision", "status")} if status in ("approved", "rejected") else None
        ),
        error=error,
        restricted=restricted,
    )
