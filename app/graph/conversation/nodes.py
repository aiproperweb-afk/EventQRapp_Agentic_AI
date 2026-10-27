"""Conversation subgraph nodes for Phase 4."""

import json
import re
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.types import interrupt

from app.graph.state import ChatState, EventAgentState
from app.schemas.requirements import (
    EventRequirements,
    IntentCategory,
    IntentOutput,
    get_missing_fields,
)
from app.services.llm import get_chat_model

MAX_EXTRACTION_ITERATIONS = 5

INTENT_DETECTION_SYSTEM_PROMPT = """You are an intent classification agent for an event management platform.
Classify the user's intent into exactly one of these categories:
- CREATE_EVENT: User wants to create, host, plan, or organize a new event.
- UPDATE_EVENT: User wants to edit, update, postpone, or cancel an existing event.
- MANAGE_SESSIONS: User wants to add, edit, or manage agenda, sessions, or speakers for an event.
- GENERAL_QUERY: User is greeting, asking a general question, asking for help, or chatting.

Return a JSON object with:
{"intent": "<CATEGORY>", "confidence": <float between 0 and 1>, "reasoning": "<brief explanation>"}
"""

REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT = """You are an event requirements extraction agent.
Extract structured event creation details from the conversation:
- title: Event title or name
- category: Event category/type (e.g., Conference, Workshop, Meetup, Concert, Webinar, Hackathon)
- date: Date or date range of the event
- location: City, venue, or address
- capacity: Integer number of attendees/capacity
- sessions: List of session objects, each with {"name": ..., "start_time": ..., "end_time": ..., "description": ...}
- ticket_tiers: List of tier objects, each with {"name": ..., "price": ..., "currency": ..., "capacity": ...}
- description: Overall event description

Return a JSON object matching these fields. If a field is not mentioned, use null.
"""


def _classify_intent_heuristic(text: str) -> IntentCategory:
    """Fallback rule-based intent classifier used for repair and offline scenarios."""
    lower = text.lower().strip()
    if not lower:
        return IntentCategory.GENERAL_QUERY

    # Check for session management
    if any(k in lower for k in ("session", "sessions", "speaker", "speakers", "agenda", "track", "tracks")):
        return IntentCategory.MANAGE_SESSIONS

    # Check for update/cancel
    if any(k in lower for k in ("update", "modify", "edit", "reschedule", "postpone", "cancel")):
        if any(w in lower for w in ("event", "date", "venue", "details", "time")):
            return IntentCategory.UPDATE_EVENT

    # Check for create event
    create_verbs = ("create", "host", "organize", "plan", "start", "new", "setup", "set up", "schedule an event", "hold an event")
    event_nouns = ("event", "conference", "meetup", "hackathon", "workshop", "webinar", "concert", "summit", "party")
    if any(verb in lower for verb in create_verbs) or any(noun in lower for noun in event_nouns):
        return IntentCategory.CREATE_EVENT

    return IntentCategory.GENERAL_QUERY


def _extract_requirements_heuristic(text: str) -> EventRequirements:
    """Fallback heuristic requirement extractor when LLM fails or is unavailable."""
    data: dict[str, Any] = {}

    # Category matching
    for cat in ("Conference", "Meetup", "Hackathon", "Workshop", "Webinar", "Concert", "Summit", "Seminar"):
        if re.search(rf"\b{cat}\b", text, re.IGNORECASE):
            data["category"] = cat
            break

    # Capacity matching (e.g., "for 500 people", "capacity of 200", "500 attendees")
    cap_match = re.search(
        r"(?:for|capacity(?:\s+of)?|expected(?:\s+to\s+have)?)\s+(\d+)\s*(?:people|attendees|participants|guests|seats)?",
        text,
        re.IGNORECASE,
    ) or re.search(r"(\d+)\s+(?:people|attendees|participants|guests|seats)", text, re.IGNORECASE)
    if cap_match:
        data["capacity"] = int(cap_match.group(1))

    # Location matching (e.g. "in Mumbai", "at Bangalore", "city: Delhi")
    loc_match = re.search(
        r"\b(?:in|at|city:?|location:?)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)",
        text,
    )
    if loc_match:
        cand = loc_match.group(1).strip()
        # Avoid common non-location capitalized words
        if cand.lower() not in ("december", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"):
            data["location"] = cand

    # Date matching (e.g. "on 15th December 2026", "on Nov 20", "2026-11-20")
    date_match = re.search(
        r"\b(?:on|date:?)\s+(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+(?:\s+\d{4})?|[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{4}-\d{2}-\d{2})",
        text,
        re.IGNORECASE,
    )
    if date_match:
        data["date"] = date_match.group(1).strip()

    # Title extraction heuristics
    called_match = re.search(
        r"\b(?:called|named)\s+([A-Za-z0-9\s]+?)(?:\s+in\b|\s+on\b|\s+for\b|\s+at\b|$)",
        text,
        re.IGNORECASE,
    )
    if called_match:
        data["title"] = called_match.group(1).strip()
    else:
        title_match = re.search(
            r"(?:create|host|organize|plan)\s+(?:\b(?:a|an|the|new)\b\s*)*([A-Za-z0-9\s]+?)(?:\s+in\b|\s+on\b|\s+for\b|\s+at\b|$)",
            text,
            re.IGNORECASE,
        )
        if title_match:
            title = title_match.group(1).strip()
            title = re.sub(
                r"^(?:conference|workshop|meetup|summit|hackathon|event)\s+(?:called|named)\s+",
                "",
                title,
                flags=re.IGNORECASE,
            ).strip()
            if len(title) > 2:
                data["title"] = title

    return EventRequirements.model_validate(data)


# -------------------------------------------------------------------------
# Node 1: load_thread
# -------------------------------------------------------------------------
def load_thread(state: EventAgentState) -> dict[str, Any]:
    """Load the existing thread/state, establish user identity and context.

    Security rule: Never trust user_id supplied by the LLM or untrusted chat.
    The authenticated user_id from system context or initial state is enforced.
    """
    thread_id = state.get("thread_id") or str(uuid4())
    # Establish authoritative user_id from state; fall back to "anonymous"
    user_id = state.get("user_id") or "anonymous"

    # Ensure conversation context structures are initialized
    requirements = state.get("requirements") or {}
    missing_fields = state.get("missing_fields") or []
    iteration = state.get("iteration") or 0
    errors = state.get("errors") or []
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("load_thread")

    return {
        "thread_id": thread_id,
        "user_id": user_id,
        "requirements": requirements,
        "missing_fields": missing_fields,
        "iteration": iteration,
        "errors": errors,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Node 2: detect_intent
# -------------------------------------------------------------------------
def detect_intent(state: EventAgentState) -> dict[str, Any]:
    """Detect user intent using structured output with rule-based fallback."""
    user_text = state.get("user_request") or ""
    if not user_text and state.get("messages"):
        for m in reversed(state["messages"]):
            if isinstance(m, HumanMessage) or getattr(m, "type", "") == "human":
                user_text = str(m.content)
                break

    detected_intent = IntentCategory.GENERAL_QUERY.value
    model = get_chat_model()

    # Try structured LLM classification first
    try:
        if hasattr(model, "with_structured_output"):
            structured_llm = model.with_structured_output(IntentOutput)
            result: IntentOutput = structured_llm.invoke([
                SystemMessage(content=INTENT_DETECTION_SYSTEM_PROMPT),
                HumanMessage(content=user_text),
            ])
            if isinstance(result, IntentOutput):
                detected_intent = result.intent.value
            elif isinstance(result, dict) and "intent" in result:
                detected_intent = IntentCategory(result["intent"]).value
        else:
            # Standard invoke with JSON parse fallback
            raw_res = model.invoke([
                SystemMessage(content=INTENT_DETECTION_SYSTEM_PROMPT),
                HumanMessage(content=user_text),
            ])
            parsed = json.loads(str(raw_res.content))
            detected_intent = IntentCategory(parsed["intent"]).value
    except Exception:
        # Fallback to repair/heuristic classification
        detected_intent = _classify_intent_heuristic(user_text).value

    node_trace = list(state.get("node_trace") or [])
    node_trace.append("detect_intent")

    return {
        "intent": detected_intent,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Node 3: extract_requirements
# -------------------------------------------------------------------------
def extract_requirements(state: EventAgentState) -> dict[str, Any]:
    """Extract structured EventRequirements from natural language input.

    Accumulates requirements across turns and handles invalid structured output
    with retry/repair philosophy without infinite loops.
    """
    iteration = state.get("iteration", 0) + 1
    user_text = state.get("user_request") or ""
    if not user_text and state.get("messages"):
        for m in reversed(state["messages"]):
            if isinstance(m, HumanMessage) or getattr(m, "type", "") == "human":
                user_text = str(m.content)
                break

    existing_data = state.get("requirements") or {}
    try:
        existing_req = EventRequirements.model_validate(existing_data)
    except Exception:
        existing_req = EventRequirements()

    new_req = EventRequirements()
    errors_to_add: list[str] = []
    model = get_chat_model()

    # Attempt structured extraction via LLM
    llm_succeeded = False
    try:
        if hasattr(model, "with_structured_output"):
            structured_llm = model.with_structured_output(EventRequirements)
            res = structured_llm.invoke([
                SystemMessage(content=REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT),
                HumanMessage(content=user_text),
            ])
            if isinstance(res, EventRequirements):
                new_req = res
                llm_succeeded = True
            elif isinstance(res, dict):
                new_req = EventRequirements.model_validate(res)
                llm_succeeded = True
        else:
            raw_res = model.invoke([
                SystemMessage(content=REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT),
                HumanMessage(content=user_text),
            ])
            parsed = json.loads(str(raw_res.content))
            new_req = EventRequirements.model_validate(parsed)
            llm_succeeded = True
    except Exception as exc:
        # Invalid structured output handling: record error and use repair
        errors_to_add.append(f"Structured extraction error: {type(exc).__name__}: {exc}")

    # If LLM extraction failed or produced nothing, use heuristic repair
    if not llm_succeeded:
        try:
            heuristic_req = _extract_requirements_heuristic(user_text)
            new_req = heuristic_req
        except Exception as repair_exc:
            errors_to_add.append(f"Repair extraction error: {repair_exc}")

    # Accumulate multi-turn requirements
    accumulated_req = existing_req.merge_with(new_req)

    node_trace = list(state.get("node_trace") or [])
    node_trace.append("extract_requirements")

    return {
        "requirements": accumulated_req.model_dump(),
        "iteration": iteration,
        "errors": errors_to_add,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Node 4: completeness_check
# -------------------------------------------------------------------------
def completeness_check(state: EventAgentState) -> dict[str, Any]:
    """Determine which required event creation fields are missing."""
    requirements = state.get("requirements") or {}
    missing = get_missing_fields(requirements)

    status = "requirements_complete" if not missing else "requirements_incomplete"

    node_trace = list(state.get("node_trace") or [])
    node_trace.append("completeness_check")

    return {
        "missing_fields": missing,
        "status": status,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Node 5: ask_user
# -------------------------------------------------------------------------
def ask_user(state: EventAgentState) -> dict[str, Any]:
    """Interrupt to ask the user for missing required event details."""
    missing = state.get("missing_fields") or []
    question = f"Please provide the missing event details: {', '.join(missing)}."

    # LangGraph interrupt: pauses workflow, persists state to checkpointer
    user_response = interrupt({
        "type": "missing_information",
        "missing_fields": missing,
        "question": question,
    })

    # When resumed, extract response text
    if isinstance(user_response, dict):
        new_text = str(user_response.get("user_request") or user_response.get("response") or user_response)
    else:
        new_text = str(user_response)

    node_trace = list(state.get("node_trace") or [])
    node_trace.append("ask_user")

    # Accumulate the new input into conversation messages and user_request
    messages = list(state.get("messages") or [])
    messages.append(HumanMessage(content=new_text))

    return {
        "user_request": new_text,
        "messages": messages,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Non-create Intent Handlers & Planning Placeholder
# -------------------------------------------------------------------------
def handle_general_query(state: EventAgentState) -> dict[str, Any]:
    """Handle general query intent."""
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("handle_general_query")
    return {
        "status": "general_query_handled",
        "node_trace": node_trace,
    }


def handle_update_event(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for UPDATE_EVENT intent."""
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("handle_update_event")
    return {
        "status": "update_event_deferred",
        "node_trace": node_trace,
    }


def handle_manage_sessions(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for MANAGE_SESSIONS intent."""
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("handle_manage_sessions")
    return {
        "status": "manage_sessions_deferred",
        "node_trace": node_trace,
    }


def planning_placeholder(state: EventAgentState) -> dict[str, Any]:
    """Boundary placeholder for the Planning Subgraph."""
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("planning_placeholder")
    return {
        "status": "ready_for_planning",
        "node_trace": node_trace,
    }


def handle_max_iterations(state: EventAgentState) -> dict[str, Any]:
    """Safety node preventing infinite loops when clarification exceeds bound."""
    node_trace = list(state.get("node_trace") or [])
    node_trace.append("handle_max_iterations")
    errors = list(state.get("errors") or [])
    errors.append("Maximum extraction iterations reached without completing requirements.")
    return {
        "status": "max_iterations_reached",
        "errors": errors,
        "node_trace": node_trace,
    }


# -------------------------------------------------------------------------
# Backward Compatibility: respond (legacy chat graph)
# -------------------------------------------------------------------------
def respond(state: ChatState) -> dict[str, str]:
    """Generate a response to the user's message (legacy chat graph)."""
    result = get_chat_model().invoke([HumanMessage(content=state["message"])])
    return {"response": str(result.content)}
