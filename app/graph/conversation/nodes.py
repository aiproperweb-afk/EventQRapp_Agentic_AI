"""Conversation subgraph nodes: understand the request, ask for what is missing, and read the answers."""

import re
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.types import interrupt

from app.core.config import get_settings
from app.graph.conversation.answers import (
    bare_value_questions,
    is_whole_answer,
    match_answers_in_text,
    match_option,
    read_answer,
)
from app.graph.conversation.description import suggest
from app.graph.conversation.general_rag import answer_general_query
from app.graph.conversation.grounding import (
    EVENT_NOUNS,
    candidate,
    candidates_from,
    fill_gaps,
    ground,
    read_by_rules,
    read_direct_answer,
    read_session_reply,
    without_title,
)
from app.graph.conversation.platform_match import match_platform_details
from app.graph.conversation.questions import (
    build_questions,
    pending_details,
    render,
    summary,
)
from app.graph.conversation.session_names import suggest_names
from app.graph.conversation.understanding import (
    KIND_WORDS,
    read_details,
    referred_answers,
    sort_details,
    worth_reading,
)
from app.graph.manage.understand import understand
from app.graph.planning.validation import STILL_NEEDED, session_slots
from app.graph.state import ChatState, EventAgentState
from app.prompts.extraction import (
    QUESTION_CONTEXT,
    REPAIR_MESSAGE,
    REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT,
)
from app.prompts.intent import INTENT_DETECTION_SYSTEM_PROMPT
from app.schemas.plan import event_window
from app.schemas.questions import Question
from app.schemas.requirements import (
    QUESTION_ORDER,
    EventRequirements,
    IntentCategory,
    IntentOutput,
)
from app.services.llm import get_chat_model
from app.services.platform import current_platform
from app.services.policy import refusals, screen
from app.services.policy_indic import language_of
from app.services.product_guide import about, written_answer
from app.utils.indic import has_indic, naturalize_text, normalize_indic
from app.utils.stop import STOP, STOPPED

# a conversation ends when this many rounds in a row add nothing, or after this many rounds in all
MAX_STALLED_ROUNDS = 4
MAX_QUESTION_ROUNDS = 30
# a reply the model gets wrong is asked for once more, then the rules take over
MODEL_ATTEMPTS = 2
# a run that ended in one of these has finished: the next request on the thread starts a new set of requirements
FINISHED_STATUSES = (
    "ready_for_planning", "plan_ready", "approved", "rejected", "planning_failed", "max_iterations_reached", "completed",
    "completed_with_differences", "execution_stopped", "task_done",
)
# the status of a thread whose last turn stopped before a plan came out
UNFINISHED = "unfinished"
_FINISH_FIRST = "Let us finish this event first. After that, ask me again and I will do it."
UNCLEAR_REPLY = "I could not tell which question that answers. Please answer each question below."
# typed answers to these are names and texts, which may mention anything
_FREE_TEXT = frozenset({"title", "location", "host_name", "food_options", "sessions", "sessions_confirm", "description", "description_confirm"})
# the start of something asked of the assistant, as opposed to a name or a description
REQUEST_LIKE = re.compile(
    r"^\W*(?:please\s+)?(?:how|what|why|when|where|who|can|could|will|would|show|send|resend|change|reset|pay|cancel|delete|remove|give|tell|share|list|"
    r"download|export|add|upload|make|update|edit|check|scan|e-?mail|mail|whatsapp|invite|refund|charge|enable|disable|deactivate|forgot|"
    r"i\s+(?:want|need|forgot)|also|my\s+(?:password|card|bank|bill|payment))\b|\?\s*$",
    re.IGNORECASE,
)


def _latest_user_text(state: EventAgentState) -> str:
    text = state.get("user_request") or ""
    if text:
        return text
    for message in reversed(state.get("messages") or []):
        if getattr(message, "type", "") == "human":
            return str(message.content)
    return ""


_INDIC_EVENT_RE = re.compile(r"(?:इवेंट|कार्यक्रम|सम्मेलन|शादी|পার্টি|ইভেন্ট|অনুষ্ঠান|কনফারেন্স|সম্মেলন|বিয়ে|সেমিনার|ওয়ার্কশপ|वर्कशॉप)")
_INDIC_CREATE_RE = re.compile(r"(?:बना|आयोजित|रखना|करना|করতে|বানা|আয়োজন|তৈরি|banan[ao]|banabo|korte|karna|chahiye|chai)\b", re.IGNORECASE)
_INDIC_UPDATE_RE = re.compile(r"(?:बदल|अपडेट|रद्द|स्थगित|টাল|বদল|আপডেট|বাতিল|cancel|badl[ao]|bodl)", re.IGNORECASE)
_INDIC_SESSION_RE = re.compile(r"(?:सेशन|स्पीकर|सत्र|সেশন|স্পিকার)", re.IGNORECASE)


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
    if (_INDIC_EVENT_RE.search(text) or re.search(rf"\b{nouns}", lower)) and _INDIC_UPDATE_RE.search(text):
        return IntentCategory.UPDATE_EVENT
    if (_INDIC_EVENT_RE.search(text) or re.search(rf"\b{nouns}", lower)) and _INDIC_CREATE_RE.search(text):
        return IntentCategory.CREATE_EVENT
    describes = not asks and bool(re.search(rf"\b{nouns}", lower)) and not re.search(r"\b(?:add|remove|manage|assign)\b", lower)
    details = read_by_rules(text) if describes else None
    # "Tech conference in Kolkata, 20 November, 300 people, 3 sessions": an event described with its date or size
    if details and (details.date or details.expected_guests):
        return IntentCategory.CREATE_EVENT
    if re.search(session_words, lower) or _INDIC_SESSION_RE.search(text):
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
        "pending_questions": [],
        "answers": {},
        "candidates": {},
        "clarifications": {},
        "platform_problems": {},
        "collected": {},
        "unclear_reply": False,
        "stalled": 0,
        "last_requirements": None,
        "notice": "",
        "restricted": [],
        "restricted_only": False,
        "stop_requested": False,
        "iteration": 0 if finished else state.get("iteration") or 0,
        "corrections": 0,
        "validation": {},
        "event_plan": None,
        "planning_error": None,
        "execution": {},
        "event_id": None,
        "manage": None,
        "general_reply": None,
        "focus_event_id": state.get("event_id") or state.get("focus_event_id"),
        "node_trace": ["load_thread"],
    }
    if state.get("user_request"):
        update["messages"] = [HumanMessage(content=state["user_request"])]
    return update


def take_back(state: EventAgentState) -> dict[str, Any]:
    """Planning found something to put right: carry on with the same requirements, reading no message again."""
    return {
        "user_request": "",
        "answers": {},
        "pending_questions": [],
        "missing_fields": [],
        "event_plan": None,
        "planning_error": None,
        "validation": {**(state.get("validation") or {}), "reopen": False},
        "node_trace": ["take_back"],
    }


# -------------------------------------------------------------------------
# Node 2: check_policy
# -------------------------------------------------------------------------
def check_policy(state: EventAgentState) -> dict[str, Any]:
    """Refuse what the assistant is not permitted to do, before any model sees the message.

    Runs on the first message and on every answer. Refused parts are cut from the message, so nothing later acts on them.
    """
    answering = bool(state.get("missing_fields"))
    text = (state.get("user_request") or "") if answering else _latest_user_text(state)
    answers = dict(state.get("answers") or {})
    pending = state.get("pending_questions") or []
    update: dict[str, Any] = {"notice": "", "restricted": [], "restricted_only": False, "stop_requested": False, "node_trace": ["check_policy"]}
    refused: list[str] = []
    # "stop" while an event is being made ends it: it is not read as the answer to anything
    if (answering or state.get("status") == UNFINISHED) and not answers and STOP.match(text):
        return {**update, "stop_requested": True}

    for question in pending:
        value = answers.get(question["id"])
        if value is None or match_option(question, value, by_number=False):
            continue
        if question["id"] in _FREE_TEXT and not REQUEST_LIKE.search(value):
            continue
        topics = screen(value).keys
        if topics:
            refused += topics
            del answers[question["id"]]

    # while an event is being made, tasks on other events wait (a change of a detail is read as usual)
    task = understand(text) if answering else None
    if task and task["action"] != "edit_event" and REQUEST_LIKE.search(text):
        update["notice"] = _FINISH_FIRST
        update["user_request"] = text = ""

    found = screen(text)
    # being asked how system users check guests in, or add them, is a question to answer, not something to carry out
    if not answering and about(text) and set(found.keys) <= {"checkin", "staff"}:
        found = screen("")
    # a message that is plainly the one text asked for ("Password Security Workshop") is that text, not a request
    names_something = answering and len(pending) == 1 and pending[0]["id"] in _FREE_TEXT and not REQUEST_LIKE.search(text)
    if found.topics and not names_something:
        refused += found.keys
        text = found.remainder
        update["user_request"] = text
    if not refused:
        return update

    keys = list(dict.fromkeys(refused))[:3]
    if answering:
        only = not text and not answers
    else:
        # at the start, what is left has to be a request to create an event
        only = _classify_intent_heuristic(text) != IntentCategory.CREATE_EVENT and not understand(text)
    update.update(notice=refusals(keys, language_of(text, *answers.values(), state.get('user_request') or '')), restricted=keys, restricted_only=only, answers=answers)
    if only and not answering:
        update.pop("user_request", None)
    return update


def handle_restricted(state: EventAgentState) -> dict[str, Any]:
    """The whole request was something the assistant does not do."""
    return {"status": "not_permitted", "node_trace": ["handle_restricted"]}


def handle_stop(state: EventAgentState) -> dict[str, Any]:
    """The person asked to stop making this event."""
    return {"status": "task_done", "manage": {"step": "end", "message": STOPPED}, "missing_fields": [], "pending_questions": [], "node_trace": ["handle_stop"]}


# -------------------------------------------------------------------------
# Node 3: detect_intent
# -------------------------------------------------------------------------
def detect_intent(state: EventAgentState) -> dict[str, Any]:
    """Detect user intent using structured output with rule-based fallback."""
    if state.get("status") == UNFINISHED:  # an event is already being made
        return {"intent": IntentCategory.CREATE_EVENT.value, "node_trace": ["detect_intent"]}
    user_text = _latest_user_text(state)
    if about(user_text):  # asking to be told about the product: nothing is to be done
        return {"intent": IntentCategory.GENERAL_QUERY.value, "node_trace": ["detect_intent"]}
    # a task on an existing event is recognised by rule, so the people it names never reach the model
    if task := understand(user_text):
        return {"intent": IntentCategory.UPDATE_EVENT.value, "manage": {**task, "text": user_text, "step": "work"}, "node_trace": ["detect_intent"]}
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
# Node 4: apply_answers
# -------------------------------------------------------------------------
def _today():
    return datetime.now(ZoneInfo(get_settings().default_time_zone)).date()


def _settled(requirements: dict[str, Any], name: str) -> bool:
    if name == "description":
        return requirements.get("description_choice") is not None
    if name == "expected_guests" and requirements.get("expected_guests_skipped"):
        return True
    return requirements.get(name) not in (None, [])


def _read_further(
    text: str,
    asked: list[dict[str, Any]],
    requirements: dict[str, Any],
    candidates: dict[str, Any],
    details: list | None = None,
    skip: set[str] | frozenset[str] = frozenset(),
    answered: list[str] | None = None,
) -> None:
    """Fill what is still empty from a reading in any language. Nothing the rules or the user already settled is replaced."""
    today = _today()
    if details is None:
        details = read_details(get_chat_model(), text, today, asked, requirements)
    if {"sessions", "sessions_confirm"} & {q.get("id") for q in asked}:
        skip = set(skip) | {"date", "start_time", "end_time", "title", "location"}  # these words are about the sessions
    # words that already are an answer ("Pune Food Festival") are not read again as another detail
    used = [value.casefold() for value in answered or []]
    organizer = str(requirements.get("organizer_name") or "").casefold()
    details = [
        d
        for d in details
        if not any(d.quote.casefold() in value for value in used)
        # whose account an event is for is not who hosts it
        and not (d.field == "host_name" and (d.value.casefold() == organizer or re.search(r"organi[sz]er", d.quote, re.IGNORECASE)))
    ]
    taken, to_confirm = sort_details(details, text, today, asked)

    for name, value in taken.items():
        if name in skip or _settled(requirements, name):
            continue
        changes, again = read_answer(name, value, requirements, today)
        requirements.update({key: change for key, change in changes.items() if key == name or not _settled(requirements, key)})
        if name == "food_options" and changes and requirements.get("food") is None:
            requirements["food"] = True
        if again:
            candidates[name] = again
        else:
            candidates.pop(name, None)
    for name, offered in to_confirm.items():
        if name not in skip and not _settled(requirements, name):
            candidates.setdefault(name, offered)


def _is_reference_only(message: str) -> bool:
    return len(message.split()) <= 6


_CHOICE_REPLIES = ("invitation_type", "rsvp", "food", "session_choice", "session_order", "sessions_confirm")


def apply_answers(state: EventAgentState) -> dict[str, Any]:
    """Take the answers to the pending questions, by rule and semantic matching."""
    pending = state.get("pending_questions") or []
    answers = dict(state.get("answers") or {})
    message = (state.get("user_request") or "").strip()
    unclear = False
    unsure: dict[str, Any] = {}
    read = None  # the model's reading of this message, once it has been asked
    beyond = ""  # a reply used up by its answers, which may state more than was asked
    if message and pending:
        kinds = bare_value_questions(message)
        named = [q for q in pending if q["id"] not in answers and match_option(q, message, by_number=False)]
        # (the number of an option is not a lone value)
        numbered = len(pending) == 1 and match_option(pending[0], message) is not None
        if kinds and len(named) != 1 and not numbered:
            # a lone time, date or number answers the one open question of its kind; otherwise it is not guessed where it goes
            fitting = [q for q in pending if q["id"] in kinds and q["id"] not in answers]
            if len(fitting) == 1:
                answers[fitting[0]["id"]] = message
            else:
                unclear = True
            message = ""
        elif len(pending) == 1:
            question = pending[0]
            if question["id"] not in answers and (match_option(question, message) or is_whole_answer(question["id"], message)):
                answers[question["id"]], message = message, ""
            elif question["id"] in _CHOICE_REPLIES and has_indic(message):  # "हाँ", "না" and the like
                natural = naturalize_text(message).strip(" .।!")
                if is_whole_answer(question["id"], natural):
                    answers[question["id"]], message = natural, ""
        elif len(named) == 1:
            answers[named[0]["id"]], message = message, ""

        if message:
            for name, value in referred_answers([q for q in pending if q["id"] not in answers], message).items():
                answers[name] = value
            if len(pending) == 1 and pending[0]["id"] in answers and _is_reference_only(message):
                beyond, message = message, ""
        if message:
            natural_msg = naturalize_text(message)
            rule_matched = match_answers_in_text(pending, natural_msg, answers)
            answers.update(rule_matched)
            still_open = [q for q in pending if q["id"] not in answers]
            if still_open and (len(still_open) > 1 or len(message.split()) >= 2 or not message.isascii()):
                wanted = {q["id"] for q in still_open}
                read = read_details(get_chat_model(), message, _today(), still_open, state.get("requirements"))
                taken, to_confirm = sort_details(read, message, _today(), still_open)
                answers.update({name: value for name, value in taken.items() if name in wanted})
                unsure = {name: offered for name, offered in to_confirm.items() if name in wanted}
            if any(q["id"] in answers for q in pending) and all(q["id"] in answers for q in pending):
                beyond, message = message, ""

    requirements = dict(state.get("requirements") or {})
    candidates = dict(state.get("candidates") or {})
    today = _today()
    candidates.update(unsure)  # understood, but to be confirmed: the question stays open with the reading offered
    for question in pending:
        name = question["id"]
        if name not in answers:
            continue
        value = match_option(question, answers[name]) or answers[name]
        changes, again = read_answer(name, value, requirements, today)
        requirements.update(changes)
        candidates.pop(name, None)
        for changed in changes:
            candidates.pop(changed, None)
        if again:
            # the old value, if any, no longer stands
            if name in requirements and name not in changes and name != "session_order":
                requirements[name] = [] if name in ("sessions", "food_options") else None
            candidates[name] = again

    if len(beyond.split()) >= 3 or (beyond and not beyond.isascii()):
        # what else the reply says is kept now, so that it is not asked for later
        asked = {q["id"] for q in pending}
        own_words = [str(answers[n]) for n in ("title", "location", "host_name", "description", "contact_number") if n in answers]
        rest = beyond
        for value in own_words:
            rest = re.sub(re.escape(value), " ", rest, flags=re.IGNORECASE)
        ruled = read_by_rules(normalize_indic(rest)).model_dump(exclude_unset=True)
        about_sessions = {"date", "start_time", "end_time", "ends_next_day", "title", "location"} if asked & {"sessions", "sessions_confirm"} else set()
        for name, value in ruled.items():
            if name == "organizer_name" and "organizer" not in asked and value and value != requirements.get("organizer_name"):
                # an administrator naming another organizer replaces the earlier one, as in a message without answers
                # (EventRequirements.merge_with); the one found before no longer stands and is looked for again
                requirements["organizer_name"], requirements["organizer_id"] = value, None
            elif name not in asked | about_sessions and value not in (None, [], False) and not _settled(requirements, name):
                requirements[name] = value
        _read_further(beyond, pending, requirements, candidates, read, skip=asked, answered=own_words)

    return {
        "requirements": EventRequirements.model_validate(requirements).model_dump(),
        "candidates": candidates,
        "user_request": message,
        "answers": {},
        # what is left of the message can only answer what was not answered
        "pending_questions": [q for q in pending if q["id"] not in answers],
        "unclear_reply": unclear,
        "node_trace": ["apply_answers"],
    }


# -------------------------------------------------------------------------
# Node 5: extract_requirements
# -------------------------------------------------------------------------
def extract_requirements(state: EventAgentState) -> dict[str, Any]:
    """Read the details a message states, so that they are not asked again.

    What the user plainly wrote is taken; what the model or an unclear wording only suggests is kept as a candidate to confirm.
    Requirements accumulate across turns, and a failing model cannot loop: it is tried twice, then the rules are used.
    """
    user_text = _latest_user_text(state)
    rule_text = normalize_indic(user_text)
    indic = has_indic(user_text)
    asked = [q["id"] for q in state.get("pending_questions") or []] if state.get("missing_fields") else []

    try:
        existing = EventRequirements.model_validate(state.get("requirements") or {})
    except ValueError:
        existing = EventRequirements()

    errors: list[str] = []
    suggested = EventRequirements()
    raw_suggested = EventRequirements()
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
            raw_suggested = result
            suggested = ground(result, rule_text)
            break
        except Exception as exc:  # noqa: BLE001 - recorded, repaired once, then the rules take over
            errors.append(f"Structured extraction error: {type(exc).__name__}: {str(exc)[:200]}")
            if attempt + 1 < MODEL_ATTEMPTS:
                prompt.append(HumanMessage(content=REPAIR_MESSAGE.format(error=type(exc).__name__)))

    # besides what the rules read, grounded model extractions fill asked fields and clean up greedy regex spans
    lower_no_title = without_title(rule_text).lower()
    lower_text = rule_text.lower()
    written_type = suggested.category if suggested.category and suggested.category.lower() in lower_no_title else None
    written_sub = suggested.subcategory if suggested.subcategory and suggested.subcategory.lower() in lower_text else None
    checked: dict[str, Any] = {"category": written_type, "subcategory": written_sub, "contact_number": suggested.contact_number}
    if indic:
        # Cross-script Hindi/Bengali input cannot be matched by ASCII substring in ground()
        for field in ("title", "category", "subcategory", "location", "host_name", "invitation_type"):
            val = getattr(raw_suggested, field, None)
            if field in ("title", "location", "host_name") and val and str(val).casefold() not in user_text.casefold():
                continue  # not the user's words: the reading below offers it for confirmation
            if field == "title" and val and re.search(KIND_WORDS, str(val)):
                continue  # says what kind of event it is, not what it is called
            if val and not checked.get(field):
                checked[field] = val
    if "host_name" in asked and suggested.host_name:
        checked["host_name"] = suggested.host_name
    if "location" in asked and suggested.location:
        checked["location"] = suggested.location
    if "title" in asked and suggested.title:
        checked["title"] = suggested.title
    if "invitation_type" in asked and suggested.invitation_type:
        checked["invitation_type"] = suggested.invitation_type
    if ("session_choice" in asked or "sessions" in asked) and suggested.session_choice:
        checked["session_choice"] = suggested.session_choice

    ruled = read_by_rules(rule_text)
    # Prefer cleaner model-grounded title/location when greedy regex captured a long trailing clause
    if suggested.title and ruled.title and suggested.title.lower() in ruled.title.lower() and len(suggested.title) < len(ruled.title):
        ruled = ruled.model_copy(update={"title": suggested.title})
    if suggested.location and ruled.location and suggested.location.lower() in ruled.location.lower() and len(suggested.location) < len(ruled.location):
        ruled = ruled.model_copy(update={"location": suggested.location})

    stated = fill_gaps(ruled, EventRequirements.model_validate({k: v for k, v in checked.items() if v}))
    found = read_direct_answer(rule_text, asked, read_session_reply(rule_text, asked, stated))
    accumulated = existing.merge_with(found).model_dump()

    candidates = dict(state.get("candidates") or {})
    for name in found.model_dump(exclude_unset=True):
        candidates.pop(name, None)
    for name, offered in candidates_from(suggested, rule_text, _today()).items():
        if name in ("date", "start_time", "end_time", "rsvp_last_date"):
            # a new, unclear date or time replaces the earlier one: it is asked about
            if getattr(found, name) is None:
                accumulated[name] = None
                candidates[name] = offered
        elif not accumulated.get(name):
            candidates[name] = offered

    accumulated = EventRequirements.model_validate(accumulated).model_dump()
    if worth_reading(user_text):
        _read_further(user_text, state.get("pending_questions") or [] if asked else [], accumulated, candidates)
        accumulated = EventRequirements.model_validate(accumulated).model_dump()
    nothing_new = bool(asked) and bool(user_text.strip()) and accumulated == existing.model_dump() and candidates == (state.get("candidates") or {})
    return {
        "requirements": accumulated,
        "candidates": candidates,
        "unclear_reply": nothing_new,
        "errors": errors,
        "node_trace": ["extract_requirements"],
    }


# -------------------------------------------------------------------------
# Node 6: match_platform
# -------------------------------------------------------------------------
def match_platform(state: EventAgentState) -> dict[str, Any]:
    """Match the category to the platform's list and, for an administrator, find the organizer the event is for."""
    text = (state.get("user_request") or "") if state.get("missing_fields") else _latest_user_text(state)
    if state.get("validation"):  # handed back by planning or review: no message is read again
        text = ""
    requirements, problems = match_platform_details(state.get("requirements") or {}, current_platform(), text)
    return {"requirements": requirements, "platform_problems": problems, "node_trace": ["match_platform"]}


# -------------------------------------------------------------------------
# Node 7: suggest_description
# -------------------------------------------------------------------------
def suggest_description(state: EventAgentState) -> dict[str, Any]:
    """Write a description to offer, when the user asked for one and the facts it needs are known."""
    req = dict(state.get("requirements") or {})
    wanted = req.get("description_choice") == "SUGGEST" and req.get("description_suggestion") is None
    if not (wanted and req.get("title") and req.get("category") and req.get("location")):
        return {"node_trace": ["suggest_description"]}
    try:
        text, errors = suggest(get_chat_model(), req["title"], req["category"], req["location"])
    except Exception as exc:  # noqa: BLE001 - no model: the user types one instead
        text, errors = "", [f"Description suggestion error: {type(exc).__name__}"]
    req["description_suggestion"] = text
    return {"requirements": req, "errors": errors, "node_trace": ["suggest_description"]}


# -------------------------------------------------------------------------
# Node 8: suggest_sessions
# -------------------------------------------------------------------------
def suggest_sessions(state: EventAgentState) -> dict[str, Any]:
    """Propose names for the sessions the user asked for without naming them. They are only offered: the user accepts them or not."""
    req = dict(state.get("requirements") or {})
    wanted = req.get("session_choice") == "MULTIPLE" and req.get("sessions_suggestion") == "ASKED" and not req.get("sessions")
    today = _today()
    # until the event's date and times are settled there is nothing to share out
    window = event_window(req, today, None) if wanted else None
    if not (req.get("title") and req.get("category") and window and window[1] > window[0]):
        return {"node_trace": ["suggest_sessions"]}
    errors: list[str] = []
    names: list[str] = []
    slots = session_slots(req, today)
    if slots:
        names = list(req.get("suggested_session_names") or [])
        if len(names) != len(slots):
            try:
                names, errors = suggest_names(get_chat_model(), req["title"], req["category"], len(slots))
            except Exception as exc:  # noqa: BLE001 - no model: the user lists them instead
                names, errors = [], [f"Session suggestion error: {type(exc).__name__}"]
    req["suggested_session_names"] = names
    if not names:
        req["sessions_suggestion"] = "FAILED"
    return {"requirements": req, "errors": errors, "node_trace": ["suggest_sessions"]}


# -------------------------------------------------------------------------
# Node 9: completeness_check
# -------------------------------------------------------------------------
def completeness_check(state: EventAgentState) -> dict[str, Any]:
    """What is still missing, unclear or unusable, and the questions that will ask for it."""
    requirements = state.get("requirements") or {}
    platform = current_platform()
    now = datetime.now(ZoneInfo(get_settings().default_time_zone))
    # what planning handed back is asked about with its reason, whether or not the rules here would have found it
    handed_back = {
        name: candidate("" if reason == STILL_NEEDED else reason)
        for name, reason in ((state.get("validation") or {}).get("problems") or {}).items()
        if name in QUESTION_ORDER
    }
    platform_problems = {**handed_back, **(state.get("platform_problems") or {})}
    missing, problems = pending_details(requirements, platform, platform_problems, now)

    # a reading waiting to be confirmed is kept until its detail has an answer
    candidates = {name: value for name, value in (state.get("candidates") or {}).items() if missing and (name in missing or not requirements.get(name))}
    notes: dict[str, dict[str, Any]] = {}
    for name in missing:
        found = [source for source in (platform_problems.get(name), (state.get("candidates") or {}).get(name)) if source]
        texts = [problems.get(name), *(source.get("note") for source in found)]
        if name == "description" and requirements.get("description_choice") == "SUGGEST" and requirements.get("description_suggestion") == "":
            texts.append("I could not write a suggestion just now.")
        if name == "sessions" and requirements.get("sessions_suggestion") == "FAILED" and not requirements.get("sessions"):
            texts.append("I could not suggest sessions just now.")
        options = [option for source in found for option in source.get("options", [])]
        notes[name] = {"note": " ".join(dict.fromkeys(filter(None, texts))), "options": options}

    questions = build_questions(missing, requirements, platform, notes, now.date())
    rounds = state.get("iteration") or 0
    unchanged = rounds > 0 and state.get("last_requirements") == requirements
    return {
        "missing_fields": missing,
        "clarifications": {name: note["note"] for name, note in notes.items() if note["note"]},
        "candidates": candidates,
        "pending_questions": [question.model_dump() for question in questions],
        "collected": summary(requirements, list(problems) + list(platform_problems), now.date()),
        "validation": {},
        "stalled": (state.get("stalled") or 0) + 1 if unchanged else 0,
        "last_requirements": requirements,
        "status": "requirements_complete" if not missing else "requirements_incomplete",
        "node_trace": ["completeness_check"],
    }


# -------------------------------------------------------------------------
# Node 10: ask_user
# -------------------------------------------------------------------------
def _said(message: str, answers: dict[str, str], questions: list[dict[str, Any]]) -> str:
    """The user's reply as one readable line each, for the conversation history."""
    lines = [message] if message else []
    for question in questions:
        value = answers.get(question["id"])
        if value is not None:
            label = next((o["label"] for o in question["options"] if o["value"] == value), value)
            lines.append(f"{question['header']}: {label}")
    return "\n".join(lines)


def ask_user(state: EventAgentState) -> dict[str, Any]:
    """Interrupt to ask the pending questions; the run resumes with a typed message, answers by question id, or both."""
    questions = state.get("pending_questions") or []
    known = state.get("collected") or {}
    missing_fields = state.get("missing_fields") or []
    lead = UNCLEAR_REPLY if state.get("unclear_reply") else ""
    question = render([Question.model_validate(q) for q in questions], known, lead, total_missing=len(missing_fields))
    notice = state.get("notice") or ""
    if notice:
        question = f"{notice}\n\nTo continue with your event:\n{question}"

    # LangGraph interrupt: pauses workflow, persists state to checkpointer
    reply = interrupt({
        "type": "missing_information",
        "missing_fields": state.get("missing_fields") or [],
        "questions": questions,
        "collected": known,
        "question": question,
    })

    if isinstance(reply, dict):
        message = str(reply.get("message") or reply.get("user_request") or reply.get("response") or "")
        answers = {str(k): str(v) for k, v in (reply.get("answers") or {}).items()}
    else:
        message, answers = str(reply), {}

    return {
        "user_request": message,
        "answers": answers,
        "iteration": (state.get("iteration") or 0) + 1,
        "unclear_reply": False,
        "messages": [AIMessage(content=question), HumanMessage(content=_said(message, answers, questions))],
        "node_trace": ["ask_user"],
    }


# -------------------------------------------------------------------------
# Non-create Intent Handlers & Planning Boundary
# -------------------------------------------------------------------------
def handle_general_query(state: EventAgentState) -> dict[str, Any]:
    """Handle general query intent with EventQRApp RAG context and the configured LLM."""
    asked = str(state.get("user_request") or "")
    reply_text: str | None = written_answer(asked)
    if reply_text is None:
        try:
            reply_text = answer_general_query(state, current_platform(), get_chat_model())
        except Exception:
            reply_text = None
    return {"status": "general_query_handled", "general_reply": reply_text, "node_trace": ["handle_general_query"]}


def handle_update_event(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for UPDATE_EVENT intent."""
    return {"status": "update_event_deferred", "node_trace": ["handle_update_event"]}


def handle_manage_sessions(state: EventAgentState) -> dict[str, Any]:
    """Placeholder node for MANAGE_SESSIONS intent."""
    return {"status": "manage_sessions_deferred", "node_trace": ["handle_manage_sessions"]}


def hand_to_manage(state: EventAgentState) -> dict[str, Any]:
    """Boundary of the conversation subgraph: the root graph carries out the task on an existing event."""
    return {"status": "manage_requested", "node_trace": ["hand_to_manage"]}


def planning_placeholder(state: EventAgentState) -> dict[str, Any]:
    """Boundary of the conversation subgraph: the root graph continues with planning."""
    return {"status": "ready_for_planning", "node_trace": ["planning_placeholder"]}


def handle_max_iterations(state: EventAgentState) -> dict[str, Any]:
    """Safety node preventing infinite loops when clarification exceeds bound."""
    return {
        "status": "max_iterations_reached",
        "errors": ["The questions went on too long without completing the event's details."],
        "node_trace": ["handle_max_iterations"],
    }


# -------------------------------------------------------------------------
# Backward Compatibility: respond (legacy chat graph)
# -------------------------------------------------------------------------
def respond(state: ChatState) -> dict[str, str]:
    """Generate a response to the user's message (legacy chat graph)."""
    result = get_chat_model().invoke([HumanMessage(content=state["message"])])
    return {"response": str(result.content)}
