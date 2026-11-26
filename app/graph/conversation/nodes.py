"""Conversation subgraph nodes for Phase 4."""

import re
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.types import interrupt

from app.core.config import get_settings
from app.graph.conversation.grounding import (
    EVENT_NOUNS,
    fill_gaps,
    ground,
    read_by_rules,
    read_direct_answer,
)
from app.graph.conversation.platform_match import match_platform_details
from app.graph.state import ChatState, EventAgentState
from app.prompts.extraction import (
    QUESTION_CONTEXT,
    REPAIR_MESSAGE,
    REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT,
)
from app.prompts.intent import INTENT_DETECTION_SYSTEM_PROMPT
from app.schemas.plan import requirement_problems
from app.schemas.requirements import (
    EventRequirements,
    IntentCategory,
    IntentOutput,
    get_missing_fields,
)
from app.services.llm import get_chat_model
from app.services.platform import current_platform
from app.services.policy import refusals, screen

# rounds of questions: the organizer, the details, the category and its kind each may take one, with room to correct an answer
MAX_EXTRACTION_ITERATIONS = 8
# a reply the model gets wrong is asked for once more, then the rules take over
MODEL_ATTEMPTS = 2
# a run that ended in one of these has finished: the next request on the thread starts a new set of requirements
FINISHED_STATUSES = ("ready_for_planning", "plan_ready", "planning_failed", "max_iterations_reached")

QUESTIONS = {
    "title": "What is the event called?",
    "category": "What type of event is it (for example a conference, workshop or meetup)?",
    "subcategory": "Which kind exactly?",
    "organizer": "Which organizer is this event for (name or e-mail address)?",
    "date": "On what date will it be held (for example {example})?",
    "location": "In which city or venue will it be held?",
    "host_name": "Who is hosting it (the name shown on the invitations)?",
    "contact_number": "Which 10-digit number can guests call?",
}


def _latest_user_text(state: EventAgentState) -> str:
    text = state.get("user_request") or ""
    if text:
        return text
    for message in reversed(state.get("messages") or []):
        if getattr(message, "type", "") == "human":
            return str(message.content)
    return ""


def _classify_intent_heuristic(text: str) -> IntentCategory:
    """Rule-based classifier used when the model fails."""
    lower = text.lower().strip()
    if not lower:
        return IntentCategory.GENERAL_QUERY
    nouns = r"(?:event|" + "|".join(EVENT_NOUNS) + r")s?\b"
    session_words = r"\b(?:session|speaker|agenda|track)s?\b"
    asks = re.match(r"^(?:what|how|why|when|where|which|who|does|do|is|are)\b", lower)

    # "create/host/plan ... <event>", unless what is being made is a session or an agenda
    made = re.search(rf"\b(?:create|host|organi[sz]e|plan|arrange|launch|set ?up|hold)\b(?P<between>[^.?!]{{0,80}}?)\b{nouns}", lower)
    if made and not asks and not re.search(session_words, made["between"]):
        return IntentCategory.CREATE_EVENT
    if re.search(r"\b(?:update|modify|edit|change|move|reschedule|postpone|cancel)\b", lower) and re.search(rf"\b(?:date|venue|details|time)\b|\b{nouns}", lower):
        return IntentCategory.UPDATE_EVENT
    describes = not asks and bool(re.search(rf"\b{nouns}", lower)) and not re.search(r"\b(?:add|remove|manage|assign)\b", lower)
    details = read_by_rules(text) if describes else None
    # "Tech conference in Kolkata, 20 November, 300 people, 3 sessions": an event described with its date or size
    if details and (details.date or details.expected_guests):
        return IntentCategory.CREATE_EVENT
    if re.search(session_words, lower):
        return IntentCategory.MANAGE_SESSIONS
    if describes and re.search(r"\b(?:need|want|would like|new)\b", lower):
        return IntentCategory.CREATE_EVENT
    return IntentCategory.GENERAL_QUERY


# -------------------------------------------------------------------------
# Node 1: load_thread
# -------------------------------------------------------------------------
def load_thread(state: EventAgentState) -> dict[str, Any]:
    """Load the existing thread/state, establish user identity and context.

    Security rule: Never trust user_id supplied by the LLM or untrusted chat.
    The authenticated user_id from system context or initial state is enforced.

    Runs at the start of a run only (a resumed clarification continues at ask_user).
    """
    finished = state.get("status") in FINISHED_STATUSES
    update: dict[str, Any] = {
        "thread_id": state.get("thread_id") or str(uuid4()),
        "user_id": state.get("user_id") or "anonymous",
        "requirements": {} if finished else state.get("requirements") or {},
        "missing_fields": [],
        "clarifications": {},
        "platform_problems": {},
        "notice": "",
        "restricted": [],
        "restricted_only": False,
        "iteration": 0 if finished else state.get("iteration") or 0,
        "event_plan": None,
        "planning_error": None,
        "node_trace": ["load_thread"],
    }
    if state.get("user_request"):
        update["messages"] = [HumanMessage(content=state["user_request"])]
    return update


# -------------------------------------------------------------------------
# Node 2: check_policy
# -------------------------------------------------------------------------
def check_policy(state: EventAgentState) -> dict[str, Any]:
    """Refuse what the assistant is not permitted to do, before any model sees the message.

    Runs on the first message and on every answer. Refused parts are cut from the message, so nothing later acts on them.
    """
    text = _latest_user_text(state)
    found = screen(text)
    update: dict[str, Any] = {"notice": "", "restricted": [], "restricted_only": False, "node_trace": ["check_policy"]}
    if not found.topics:
        return update
    answering = bool(state.get("missing_fields"))
    if answering:
        only = not found.remainder
    else:
        # at the start, what is left has to be a request to create an event
        only = _classify_intent_heuristic(found.remainder) != IntentCategory.CREATE_EVENT
    update.update(notice=refusals(found.keys), restricted=found.keys, restricted_only=only)
    if not only:
        update["user_request"] = found.remainder
    return update


def handle_restricted(state: EventAgentState) -> dict[str, Any]:
    """The whole request was something the assistant does not do."""
    return {"status": "not_permitted", "node_trace": ["handle_restricted"]}


# -------------------------------------------------------------------------
# Node 3: detect_intent
# -------------------------------------------------------------------------
def detect_intent(state: EventAgentState) -> dict[str, Any]:
    """Detect user intent using structured output with rule-based fallback."""
    user_text = _latest_user_text(state)
    detected: str | None = None
    for _ in range(MODEL_ATTEMPTS):
        try:
            structured = get_chat_model().with_structured_output(IntentOutput)
            result = structured.invoke([
                SystemMessage(content=INTENT_DETECTION_SYSTEM_PROMPT),
                HumanMessage(content=user_text),
            ])
            detected = IntentOutput.model_validate(result, from_attributes=True).intent.value
            break
        except Exception:  # noqa: BLE001, S112 - any model failure (offline, timeout, bad output) falls back to the rules
            continue

    return {
        "intent": detected or _classify_intent_heuristic(user_text).value,
        "node_trace": ["detect_intent"],
    }


# -------------------------------------------------------------------------
# Node 4: extract_requirements
# -------------------------------------------------------------------------
def extract_requirements(state: EventAgentState) -> dict[str, Any]:
    """Extract structured EventRequirements from natural language input.

    The model's reading is kept only where the user's own words support it (see grounding.py); rules fill what it missed.
    Requirements accumulate across turns, and a failing model cannot loop: it is tried twice, then the rules are used.
    """
    iteration = state.get("iteration", 0) + 1
    user_text = _latest_user_text(state)
    asked = state.get("missing_fields") or []

    try:
        existing = EventRequirements.model_validate(state.get("requirements") or {})
    except ValueError:
        existing = EventRequirements()

    errors: list[str] = []
    extracted = EventRequirements()
    prompt = [SystemMessage(content=REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT)]
    if asked:
        prompt.append(SystemMessage(content=QUESTION_CONTEXT.format(fields=", ".join(asked))))
    prompt.append(HumanMessage(content=user_text))
    for attempt in range(MODEL_ATTEMPTS):
        try:
            structured = get_chat_model().with_structured_output(EventRequirements)
            result = structured.invoke(prompt)
            if not isinstance(result, EventRequirements):
                result = EventRequirements.model_validate(result)
            extracted = ground(result, user_text)
            break
        except Exception as exc:  # noqa: BLE001 - recorded, repaired once, then the rules take over
            errors.append(f"Structured extraction error: {type(exc).__name__}: {str(exc)[:200]}")
            if attempt + 1 < MODEL_ATTEMPTS:
                prompt.append(HumanMessage(content=REPAIR_MESSAGE.format(error=type(exc).__name__)))

    found = fill_gaps(extracted, read_by_rules(user_text))
    found = read_direct_answer(user_text, asked, found)
    accumulated = existing.merge_with(found)

    return {
        "requirements": accumulated.model_dump(),
        "iteration": iteration,
        "errors": errors,
        "node_trace": ["extract_requirements"],
    }


# -------------------------------------------------------------------------
# Node 5: match_platform
# -------------------------------------------------------------------------
def match_platform(state: EventAgentState) -> dict[str, Any]:
    """Match the category to the platform's list and, for an administrator, find the organizer the event is for."""
    requirements, problems = match_platform_details(state.get("requirements") or {}, current_platform(), _latest_user_text(state))
    return {"requirements": requirements, "platform_problems": problems, "node_trace": ["match_platform"]}


# -------------------------------------------------------------------------
# Node 6: completeness_check
# -------------------------------------------------------------------------
def completeness_check(state: EventAgentState) -> dict[str, Any]:
    """Which details are missing, or present but unusable (a past date, a category the platform does not have)."""
    requirements = state.get("requirements") or {}
    settings = get_settings()
    now = datetime.now(ZoneInfo(settings.default_time_zone))
    problems = {**requirement_problems(requirements, now, settings.default_start_time), **(state.get("platform_problems") or {})}
    missing = list(dict.fromkeys([*get_missing_fields(requirements), *problems]))
    # an administrator's event belongs to an organizer: that is settled first, on its own
    if "organizer" in missing:
        missing = ["organizer"]

    return {
        "missing_fields": missing,
        "clarifications": problems,
        "status": "requirements_complete" if not missing else "requirements_incomplete",
        "node_trace": ["completeness_check"],
    }


# -------------------------------------------------------------------------
# Node 7: ask_user
# -------------------------------------------------------------------------
def ask_user(state: EventAgentState) -> dict[str, Any]:
    """Interrupt to ask the user for missing required event details."""
    missing = state.get("missing_fields") or []
    reasons = state.get("clarifications") or {}
    soon = datetime.now(ZoneInfo(get_settings().default_time_zone)) + timedelta(days=30)
    example = f"{soon.day} {soon:%B %Y}"
    questions = {
        name: " ".join(filter(None, (reasons.get(name), QUESTIONS.get(name, f"What is the {name}?").format(example=example))))
        for name in missing
    }
    notice = state.get("notice") or ""
    question = "\n".join(questions.values())
    if notice:
        question = f"{notice}\n\nTo continue with your event:\n{question}"

    # LangGraph interrupt: pauses workflow, persists state to checkpointer
    user_response = interrupt({
        "type": "missing_information",
        "missing_fields": missing,
        "questions": questions,
        "question": question,
    })

    # When resumed, extract response text
    if isinstance(user_response, dict):
        text = str(user_response.get("user_request") or user_response.get("response") or "")
    else:
        text = str(user_response)

    return {
        "user_request": text,
        "messages": [AIMessage(content=question), HumanMessage(content=text)],
        "node_trace": ["ask_user"],
    }


# -------------------------------------------------------------------------
# Non-create Intent Handlers & Planning Boundary
# -------------------------------------------------------------------------
def handle_general_query(state: EventAgentState) -> dict[str, Any]:
    """Handle general query intent."""
    return {"status": "general_query_handled", "node_trace": ["handle_general_query"]}


def handle_update_event(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for UPDATE_EVENT intent."""
    return {"status": "update_event_deferred", "node_trace": ["handle_update_event"]}


def handle_manage_sessions(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for MANAGE_SESSIONS intent."""
    return {"status": "manage_sessions_deferred", "node_trace": ["handle_manage_sessions"]}


def planning_placeholder(state: EventAgentState) -> dict[str, Any]:
    """Boundary of the conversation subgraph: the root graph continues with planning."""
    return {"status": "ready_for_planning", "node_trace": ["planning_placeholder"]}


def handle_max_iterations(state: EventAgentState) -> dict[str, Any]:
    """Safety node preventing infinite loops when clarification exceeds bound."""
    return {
        "status": "max_iterations_reached",
        "errors": ["Maximum extraction iterations reached without completing requirements."],
        "node_trace": ["handle_max_iterations"],
    }


# -------------------------------------------------------------------------
# Backward Compatibility: respond (legacy chat graph)
# -------------------------------------------------------------------------
def respond(state: ChatState) -> dict[str, str]:
    """Generate a response to the user's message (legacy chat graph)."""
    result = get_chat_model().invoke([HumanMessage(content=state["message"])])
    return {"response": str(result.content)}
