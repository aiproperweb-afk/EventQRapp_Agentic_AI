"""Routing logic for Phase 4 Conversation Subgraph."""

from app.graph.conversation.nodes import MAX_QUESTION_ROUNDS, MAX_STALLED_ROUNDS
from app.graph.state import EventAgentState
from app.schemas.requirements import IntentCategory


def route_by_entry(state: EventAgentState) -> str:
    """A new turn starts by loading the thread; one handed back by planning carries on with what it has."""
    return "take_back" if (state.get("validation") or {}).get("reopen") else "load_thread"


def route_by_policy(state: EventAgentState) -> str:
    """After the policy check: refused requests end there; during questions, a refused answer is not read and the questions are repeated."""
    answering = bool(state.get("missing_fields"))
    if state.get("stop_requested"):
        return "handle_stop"
    if state.get("restricted_only"):
        return "completeness_check" if answering else "handle_restricted"
    return "apply_answers" if answering else "detect_intent"


def route_after_answers(state: EventAgentState) -> str:
    """Anything typed besides the answers is read for further details."""
    return "extract_requirements" if state.get("user_request") else "match_platform"


def route_by_intent(state: EventAgentState) -> str:
    """Route according to the detected intent.

    Non-create intents (UPDATE_EVENT, MANAGE_SESSIONS, GENERAL_QUERY) do not enter
    the event creation requirement extraction flow.
    """
    intent = state.get("intent")

    if intent == IntentCategory.CREATE_EVENT.value:
        return "extract_requirements"
    if intent == IntentCategory.UPDATE_EVENT.value:
        return "hand_to_manage" if state.get("manage") else "handle_update_event"
    if intent == IntentCategory.MANAGE_SESSIONS.value:
        return "handle_manage_sessions"
    return "handle_general_query"


def route_by_completeness(state: EventAgentState) -> str:
    """Route according to requirements completeness with bounded retry guard.

    - Complete requests proceed to the planning subgraph placeholder.
    - Incomplete requests loop through ask_user, unless the questions stop getting anywhere.
    """
    if not state.get("missing_fields"):
        return "planning_placeholder"

    if (state.get("stalled") or 0) >= MAX_STALLED_ROUNDS or (state.get("iteration") or 0) >= MAX_QUESTION_ROUNDS:
        return "handle_max_iterations"

    return "ask_user"
