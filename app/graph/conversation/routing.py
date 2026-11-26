"""Routing logic for Phase 4 Conversation Subgraph."""

from app.graph.conversation.nodes import MAX_EXTRACTION_ITERATIONS
from app.graph.state import EventAgentState
from app.schemas.requirements import IntentCategory


def route_by_policy(state: EventAgentState) -> str:
    """After the policy check: refused requests end there; during questions, a refused answer is not read and the question is repeated."""
    answering = bool(state.get("missing_fields"))
    if state.get("restricted_only"):
        return "completeness_check" if answering else "handle_restricted"
    return "extract_requirements" if answering else "detect_intent"


def route_by_intent(state: EventAgentState) -> str:
    """Route according to the detected intent.

    Non-create intents (UPDATE_EVENT, MANAGE_SESSIONS, GENERAL_QUERY) do not enter
    the event creation requirement extraction flow.
    """
    intent = state.get("intent")

    if intent == IntentCategory.CREATE_EVENT.value:
        return "extract_requirements"
    if intent == IntentCategory.UPDATE_EVENT.value:
        return "handle_update_event"
    if intent == IntentCategory.MANAGE_SESSIONS.value:
        return "handle_manage_sessions"
    return "handle_general_query"


def route_by_completeness(state: EventAgentState) -> str:
    """Route according to requirements completeness with bounded retry guard.

    - Complete requests proceed to the planning subgraph placeholder.
    - Incomplete requests loop through ask_user unless max iterations are exceeded.
    """
    missing = state.get("missing_fields") or []
    iteration = state.get("iteration") or 0

    if not missing:
        return "planning_placeholder"

    if iteration >= MAX_EXTRACTION_ITERATIONS:
        return "handle_max_iterations"

    return "ask_user"
