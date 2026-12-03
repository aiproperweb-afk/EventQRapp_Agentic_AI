"""Review: one explicit decision on one exact version of the plan.

The plan is recorded, shown and asked about. Approve and Reject count only as the option offered for that version. A change in words
edits the plan, which then needs a new approval. The decision is written to the approval record, which is what later writes check.
"""

import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import interrupt

from app.core.config import get_settings
from app.graph.conversation.grounding import EVENT_NOUNS
from app.graph.conversation.nodes import REQUEST_LIKE
from app.graph.conversation.platform_match import match_platform_details
from app.graph.manage.understand import understand
from app.graph.planning.nodes import draft_plan, read_platform, validate_plan
from app.graph.planning.validation import check_requirements
from app.graph.review.approvals import approval_id, cannot_check, plan_digest
from app.graph.review.edits import apply_patch, read_change
from app.graph.review.summary import render_summary
from app.graph.state import EventAgentState
from app.schemas.approval import Decision, PlanPatch
from app.schemas.execution import Execution
from app.schemas.questions import Option, Question
from app.services.approval_service import current_approvals
from app.services.platform import current_platform
from app.services.policy import refusals, screen
from app.services.policy_indic import language_of
from app.utils.stop import STOP
from app.utils.turn import current_turn

# how many versions of a plan one thread may go through
MAX_REVISIONS = 20
APPROVAL_QUESTION, EDIT_QUESTION = "approval", "edit_request"
_OPTION = re.compile(r"^(approve|edit|reject|keep):([0-9a-f-]{36})$")
# words that decide, or throw the plan away: they count only as the option of the version on screen
_DECIDING = re.compile(
    r"^\W*(?:(?:yes|no|ok(?:ay)?|sure)\b[\s,]*)?(?:please\s+)?(?:i\s+)?(?:(?:approve[ds]?|reject(?:ed)?|confirm(?:ed)?|accept(?:ed)?|go ahead|create it|"
    r"(?:cancel|discard|delete|drop)(?:\s+(?:it|this|that|the))?(?:\s+(?:plan|event|one))?)(?:\s+(?:it|this|that|the plan|this plan))?)?\W*$",
    re.IGNORECASE,
)
# the new value in a change of a name or a text ("change the title to ..."), up to where something else may be asked
_NEW_TEXT = re.compile(
    r"(?P<lead>\b(?:(?:title|name|venue|location|place|host|description)\s*(?:to|as|is|:|=)|rename(?:\s+(?:it|the event))?\s+to|call (?:it|the event))\s+)"
    r"(?P<value>(?:(?!\s+(?:and|then|also|but)\b|[.;!?\n]).)+)",
    re.IGNORECASE,
)
_CHOOSE = "To approve or reject, choose that option for this version. To change something, tell me what."
# a whole new event described while a plan is waiting: it is not read as a change to that plan
_ANOTHER = re.compile(
    rf"^\W*(?:please\s+)?(?:(?:can|could) you\s+|i\s+(?:want|need|would like)\s+(?:to\s+)?)?(?:create|plan|host|organi[sz]e|arrange|set ?up|launch)\b"
    rf"[^.?!]{{0,80}}?\b(?:event|{'|'.join(EVENT_NOUNS)})s?\b",
    re.IGNORECASE,
)
_DETAILS = (
    ("title", "Event name"), ("category", "Type"), ("date", "Date"), ("start_time", "Start time"), ("end_time", "End time"),
    ("location", "Location"), ("host_name", "Host"), ("contact_number", "Contact number"), ("invitation_type", "Invitations"),
    ("rsvp", "RSVP"), ("food", "Food preference"), ("session_choice", "Sessions"), ("expected_guests", "Expected guests"),
    ("description", "Description"),
)


def _now() -> datetime:
    return datetime.now(ZoneInfo(get_settings().default_time_zone))


# -------------------------------------------------------------------------
# Node 1: open_approval
# -------------------------------------------------------------------------
def open_approval(state: EventAgentState) -> dict[str, Any]:
    """Record the plan as it will be shown. A new content is a new version; the same pending content keeps its record."""
    plan = state.get("event_plan") or {}
    digest = plan_digest(plan)
    thread_id, user_id = state.get("thread_id") or "", state.get("user_id") or ""
    approvals = current_approvals()
    previous = state.get("approval") or {}
    revision = previous.get("revision") or 0
    if previous.get("status") != "pending" or previous.get("digest") != digest:
        revision += 1
    while True:
        identifier = approval_id(thread_id, revision, digest)
        record = approvals.get(identifier)
        latest = approvals.latest(thread_id)
        # a version number is never used twice on a thread, even after a turn that stopped halfway
        if (record and record["status"] == "pending") or (record is None and (latest is None or latest["revision"] < revision)):
            break
        revision += 1
    approvals.open(identifier, thread_id, user_id, revision, plan, digest)
    return {
        "approval": {"approval_id": identifier, "revision": revision, "digest": digest, "status": "pending"},
        "review": {"step": "decide", "note": (state.get("review") or {}).get("note") or ""},
        "status": "awaiting_approval",
        "node_trace": ["open_approval"],
    }


# -------------------------------------------------------------------------
# Node 2: ask_decision
# -------------------------------------------------------------------------
def _question(state: EventAgentState) -> Question:
    approval = state["approval"]
    identifier, revision = approval["approval_id"], approval["revision"]
    if (state.get("review") or {}).get("step") == "edit":
        user = current_platform().user
        details = [("organizer", "Organizer"), *_DETAILS] if user and user.role == "ADMIN" else list(_DETAILS)
        options = [*(Option(value=value, label=label) for value, label in details), Option(value=f"keep:{identifier}", label="Nothing, show the plan again")]
        return Question(id=EDIT_QUESTION, header="Change", type="choice", options=options, allow_custom=True,
                        text="What would you like to change? Pick a detail to answer it again, or type the change.")
    choices = [(Decision.APPROVE, "Approve"), (Decision.EDIT, "Edit"), (Decision.REJECT, "Reject")]
    if revision >= MAX_REVISIONS:
        choices = [choice for choice in choices if choice[0] != Decision.EDIT]
    # say what approving does: with a sign-in it creates the event in the same step
    creates = " Approving creates the event straight away." if current_platform().user else ""
    return Question(id=APPROVAL_QUESTION, header="Decision", type="choice", allow_custom=revision < MAX_REVISIONS,
                    options=[Option(value=f"{decision}:{identifier}", label=label) for decision, label in choices],
                    text=f"Do you approve version {revision} of this plan?{creates}")


def ask_decision(state: EventAgentState) -> dict[str, Any]:
    """Interrupt with the plan and the question; the run resumes with a decision, a change in words, or both."""
    question = _question(state)
    note = (state.get("review") or {}).get("note") or ""
    notice = state.get("notice") or ""
    body = render_summary(state["event_plan"], state["approval"]["revision"]) if question.id == APPROVAL_QUESTION else ""
    lines = [question.text, "   Options: " + " | ".join(option.label for option in question.options) + (" | or type the change" if question.allow_custom else "")]
    text = "\n\n".join(filter(None, (notice, note, body, "\n".join(lines))))

    # LangGraph interrupt: pauses the workflow and persists state to the checkpointer
    reply = interrupt({
        "type": "approval",
        "questions": [question.model_dump()],
        "question": text,
        "approval": {k: state["approval"][k] for k in ("approval_id", "revision", "status")},
        "plan": state.get("event_plan"),
    })

    if isinstance(reply, dict):
        message = str(reply.get("message") or "")
        answers = {str(k): str(v) for k, v in (reply.get("answers") or {}).items()}
        turn = reply.get("turn")
    else:
        message, answers, turn = str(reply), {}, current_turn()
    said = [message] if message else []
    for name, value in answers.items():
        label = next((o.label for o in question.options if o.value == value), value)
        said.append(f"{question.header if name == question.id else name}: {label}")
    return {
        "decision": {"message": message, "answers": answers, "turn": turn},
        "notice": "",
        "restricted": [],
        "messages": [AIMessage(content=text), HumanMessage(content="\n".join(said))],
        "node_trace": ["ask_decision"],
    }


# -------------------------------------------------------------------------
# Node 3: apply_decision
# -------------------------------------------------------------------------
def _ask_again(note: str = "", step: str = "decide", **extra: Any) -> dict[str, Any]:
    return {"status": "awaiting_approval", "review": {"step": step, "note": note}, "node_trace": ["apply_decision"], **extra}


def _decided(state: EventAgentState, status: str) -> dict[str, Any]:
    update = {"status": status, "approval": {**state["approval"], "status": status}, "review": {}, "node_trace": ["apply_decision"]}
    if status == "approved":
        # creating it is due; the turn of the approving reply is the one that may start writing
        turn = (state.get("decision") or {}).get("turn")
        update |= {"execution": Execution(approval_id=state["approval"]["approval_id"], turn=turn).model_dump(), "event_id": None}
    return update


def _back_to_the_questions(state: EventAgentState, **update: Any) -> dict[str, Any]:
    """The version on screen is over: the conversation asks what is open, planning rebuilds, and the new version is asked about."""
    approvals = current_approvals()
    approvals.decide(state["approval"]["approval_id"], "superseded", state.get("user_id") or "")
    return {
        "status": "needs_correction",
        "approval": {**state["approval"], "status": "superseded"},
        "review": {},
        "event_plan": None,
        "corrections": 0,
        "iteration": 0,
        "stalled": 0,
        "last_requirements": None,
        "node_trace": ["apply_decision"],
        **update,
    }


def _screen(text: str) -> tuple[list[str], str]:
    """(the refused subjects, the text without them). A new name that merely mentions such a word stays a name."""
    held: list[str] = []

    def hold(match: re.Match[str]) -> str:
        if REQUEST_LIKE.search(match["value"]):
            return match[0]
        held.append(match["value"])
        return f"{match['lead']}NEWTEXT{len(held) - 1}X"

    found = screen(_NEW_TEXT.sub(hold, text))
    if not found.topics:
        return [], text
    remainder = re.sub(r"NEWTEXT(\d+)X", lambda m: held[int(m[1])], found.remainder)
    return found.keys, remainder


def _approve(state: EventAgentState) -> dict[str, Any]:
    platform = current_platform()
    shown = state.get("event_plan") or {}
    requested = platform.requested_organizer_id
    if requested and requested != (shown.get("organizer") or {}).get("organizer_id"):
        return _ask_again("This plan is for a different organizer. To change the organizer, choose Edit.")
    if reason := cannot_check(platform):
        return _ask_again(f"{reason}, so the plan cannot be approved yet. Please try again in a moment.")
    # the same checks as planning, on the platform as it is now (a type that could not be matched earlier is matched first)
    requirements, _ = match_platform_details(state.get("requirements") or {}, platform, "")
    problems = check_requirements(requirements, platform, _now())
    if problems:
        return _back_to_the_questions(state, validation={"reopen": True, "problems": problems})
    # and the same plan: what the platform sets (the price, its switches) may have changed since it was shown
    current = {**state, "requirements": requirements}
    snapshot = read_platform(current)["platform"]
    drafted = draft_plan({**current, "platform": snapshot})
    checked = validate_plan(drafted)
    if checked.get("planning_error"):
        return _back_to_the_questions(state, validation={"reopen": True, "problems": {}})
    if plan_digest(checked["event_plan"]) != state["approval"]["digest"]:
        note = "The platform's figures or settings differ from what you saw, so this is a new version. Please check it."
        return _ask_again(note, "open", event_plan=checked["event_plan"], platform=snapshot, requirements=requirements)
    current_approvals().decide(state["approval"]["approval_id"], "approved", state.get("user_id") or "")
    return _decided(state, "approved")


def _edit(state: EventAgentState, patch: PlanPatch, notice: dict[str, Any]) -> dict[str, Any]:
    unread = "; ".join(f"'{part}'" for part in patch.not_understood)
    if patch.is_empty:
        note = f"I could not tell what to change from {unread}." if unread else "I could not tell what to change."
        return _ask_again(note, "edit", **notice)
    requirements = state.get("requirements") or {}
    updated = apply_patch(requirements, patch)
    if updated == requirements and not patch.candidates:
        return _ask_again("That is already what the plan says.", **notice)
    if unread:  # shown with whatever comes next: a question about the change, or the new version
        said = [notice.get("notice"), f"I did not change anything for {unread}."]
        notice = {**notice, "notice": "\n\n".join(filter(None, said))}
    return _back_to_the_questions(state, requirements=updated, candidates=patch.candidates, validation={"reopen": True, "problems": {}}, **notice)


def apply_decision(state: EventAgentState) -> dict[str, Any]:
    """Act on the reply, once, and only on the version it was given for."""
    approval = state["approval"]
    record = current_approvals().get(approval["approval_id"])
    if record is None or record["status"] == "superseded":
        return _ask_again(step="open")
    if record["status"] in ("approved", "rejected"):  # decided in a turn that stopped before saying so
        return _decided(state, record["status"])
    decision = state.get("decision") or {}
    if decision.get("turn") != current_turn():
        # replayed from a turn that failed: the newer reply goes to the question asked again
        return _ask_again("Your last reply could not be completed. Please choose again.", (state.get("review") or {}).get("step") or "decide")

    answers = decision.get("answers") or {}
    message = (decision.get("message") or "").strip()
    step = (state.get("review") or {}).get("step") or "decide"
    answer = (answers.get(APPROVAL_QUESTION) or answers.get(EDIT_QUESTION) or "").strip()

    chosen = _OPTION.match(answer)
    if chosen:
        verb, identifier = chosen.groups()
        if identifier != approval["approval_id"]:
            return _ask_again("That choice was for an earlier version of the plan.")
        if verb == "keep":
            return _ask_again()
        if verb != "edit" and message:
            return _ask_again("You sent a message together with that choice, so nothing was decided. Choose again, or send only the change.")
        if verb == "approve":
            return _approve(state)
        if verb == "reject":
            current_approvals().decide(approval["approval_id"], "rejected", state.get("user_id") or "")
            return _decided(state, "rejected")
        if not message:
            return _ask_again(step="edit")
        answer = ""

    if step == "edit" and answer in {name for name, _ in _DETAILS} | {"organizer"}:
        if answer == "organizer" and not (current_platform().user and current_platform().user.role == "ADMIN"):
            return _ask_again("Your events are always your own.", "edit")
        return _edit(state, PlanPatch(reopen=[answer]), {})

    # "stop" throws this plan away: nothing is created either way
    if not answer and STOP.match(message):
        current_approvals().decide(approval["approval_id"], "rejected", state.get("user_id") or "")
        return _decided(state, "rejected")

    text = "\n".join(filter(None, (answer, message)))
    if not text or _DECIDING.match(text):
        return _ask_again(_CHOOSE if step == "decide" else f"{_CHOOSE} To see the plan again, pick that option.", step)
    if _ANOTHER.match(text):
        return _ask_again("To start a different event, choose Reject first and then describe it. To change this plan, say what to change.", step)
    # tasks on other events wait until this plan is decided
    if (task := understand(text)) and task["action"] != "edit_event" and REQUEST_LIKE.search(text):
        return _ask_again("Approve or reject this plan first. After that, ask me again and I will do it.", step)
    # a change in words goes through the same screening as any message
    refused, text = _screen(text)
    notice: dict[str, Any] = {}
    if refused:
        notice = {"notice": refusals(refused, language_of(text)), "restricted": refused}
        if not text:
            return _ask_again("", "decide", **notice)
    if approval["revision"] >= MAX_REVISIONS:
        return _ask_again("This plan has been changed as often as one conversation allows. Approve or reject it, or start a new one.", **notice)
    return _edit(state, read_change(text, state.get("requirements") or {}, _now().date()), notice)
