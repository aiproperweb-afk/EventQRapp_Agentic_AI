"""Execution: create the approved event and its sessions, read them back, and report.

Writing is allowed only in the turn whose reply asked for it: the approval, or "Try again". A step reached any other way (a failed
turn replayed, a restart) asks first. Every write goes through the tools, which check the approval and never create twice.
"""

import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import interrupt

from app.graph.execution.executor import failure_of, steps_of
from app.graph.execution.report import render_pause
from app.graph.execution.verification import differences
from app.graph.review.approvals import ApprovalRequiredError
from app.graph.state import EventAgentState
from app.schemas.execution import Execution, StepFailure
from app.schemas.plan import EventPlan
from app.schemas.questions import Option, Question
from app.services.approval_service import current_approvals
from app.services.platform import BackendPlatform, current_platform
from app.services.policy import refusals, screen
from app.services.policy_indic import language_of
from app.services.write_service import current_writes
from app.tools.custom.backend import BackendError
from app.tools.custom.events import create_event, get_event
from app.tools.custom.sessions import create_session, get_sessions
from app.tools.custom.writing import Writer
from app.utils.turn import current_turn, renew_hold

EXECUTION_QUESTION = "execution"
# how often one plan may be tried again
MAX_ROUNDS = 10
_OPTION = re.compile(r"^(retry|stop):([0-9a-f-]{36})$")
_CHOOSE = "Choose Try again or Stop here."
_SIGN_IN = StepFailure(code="UNAUTHORIZED", message="Creating the event needs your sign-in.", retryable=True)


def _writer() -> Writer | None:
    platform = current_platform()
    if not isinstance(platform, BackendPlatform) or platform.user is None:
        return None
    return Writer(platform, current_approvals(), current_writes())


def _execution(state: EventAgentState) -> Execution:
    return Execution.model_validate(state["execution"])


def _plan(execution: Execution) -> EventPlan:
    """The approved plan, from its record."""
    return EventPlan.model_validate(current_approvals().get(execution.approval_id)["snapshot"])


def _event_id(execution: Execution) -> str | None:
    event = execution.steps[0] if execution.steps else None
    return event.result_id if event and event.status == "done" else None


def _update(node: str, execution: Execution, step: str, shown_as: str = "executing", **change: Any) -> dict[str, Any]:
    """The state after `node`: the execution with `change`, the node to run next, and the status of the run."""
    execution = execution.model_copy(update={"step": step, **change})
    return {"execution": execution.model_dump(), "event_id": _event_id(execution), "status": shown_as, "node_trace": [node]}


def _which(state: EventAgentState, execution: Execution) -> dict[str, str]:
    return {"thread_id": state.get("thread_id") or "", "approval_id": execution.approval_id}


def _failed(node: str, execution: Execution, writer: Writer, index: int | None, error: ApprovalRequiredError | BackendError) -> dict[str, Any]:
    """Record why a step failed, and ask what to do, or end when nothing can be done."""
    failure = failure_of(error)
    steps = steps_of(_plan(execution), execution.approval_id, writer.records, (index, failure))
    return _update(node, execution, "stop" if failure.final else "ask", failure=failure, steps=steps, note="")


# -------------------------------------------------------------------------
# Node 1: begin_execution
# -------------------------------------------------------------------------
def begin_execution(state: EventAgentState) -> dict[str, Any]:
    execution = _execution(state)
    writer = _writer()
    if writer is None:
        # without a sign-in nothing can be created: the plan stays approved
        return _update("begin_execution", execution, "end", "approved", status="unavailable")
    return _update("begin_execution", execution, "create_event", steps=steps_of(_plan(execution), execution.approval_id, writer.records))


# -------------------------------------------------------------------------
# Node 2: create_event
# -------------------------------------------------------------------------
def create_the_event(state: EventAgentState) -> dict[str, Any]:
    execution, writer = _execution(state), _writer()
    if writer is None:
        return _update("create_event", execution, "ask", failure=_SIGN_IN)
    if execution.turn != current_turn():
        return _update("create_event", execution, "ask", failure=None)
    renew_hold()
    try:
        create_event(writer, **_which(state, execution))
    except (ApprovalRequiredError, BackendError) as error:
        return _failed("create_event", execution, writer, None, error)
    steps = steps_of(_plan(execution), execution.approval_id, writer.records)
    return _update("create_event", execution, "create_sessions", failure=None, steps=steps)


# -------------------------------------------------------------------------
# Node 3: create_sessions
# -------------------------------------------------------------------------
def create_the_sessions(state: EventAgentState) -> dict[str, Any]:
    """In the plan's order (the first is the entry session), stopping at the first that fails."""
    execution, writer = _execution(state), _writer()
    if writer is None:
        return _update("create_sessions", execution, "ask", failure=_SIGN_IN)
    if execution.turn != current_turn():
        return _update("create_sessions", execution, "ask", failure=None)
    plan = _plan(execution)
    for index in range(len(plan.sessions)):
        renew_hold()  # up to a hundred sessions can take longer than the hold lasts
        try:
            create_session(writer, index=index, **_which(state, execution))
        except (ApprovalRequiredError, BackendError) as error:
            return _failed("create_sessions", execution, writer, index, error)
    return _update("create_sessions", execution, "verify", failure=None, steps=steps_of(plan, execution.approval_id, writer.records))


# -------------------------------------------------------------------------
# Node 4: verify
# -------------------------------------------------------------------------
def _read_back(state: EventAgentState, execution: Execution, writer: Writer) -> tuple:
    which = _which(state, execution)
    return differences(_plan(execution), get_event(writer, **which), get_sessions(writer, **which))


def verify(state: EventAgentState) -> dict[str, Any]:
    """The result is what the platform holds, read back and compared with the approved plan."""
    execution, writer = _execution(state), _writer()
    if writer is None:
        return _update("verify", execution, "ask", failure=_SIGN_IN)
    try:
        found = _read_back(state, execution, writer)
    except BackendError as error:
        failure = failure_of(error)
        return _update("verify", execution, "stop" if failure.final else "ask", failure=failure, note="")
    status = "completed_with_differences" if found else "completed"
    return _update("verify", execution, "end", status, status=status, failure=None, checked=True, differences=found, note="")


# -------------------------------------------------------------------------
# Node 5: ask_resume
# -------------------------------------------------------------------------
def _question(execution: Execution) -> Question:
    options = [Option(value=f"stop:{execution.approval_id}", label="Stop here")]
    if execution.rounds < MAX_ROUNDS:
        options.insert(0, Option(value=f"retry:{execution.approval_id}", label="Try again"))
    return Question(id=EXECUTION_QUESTION, header="Creating", type="choice", options=options, allow_custom=False,
                    text="Shall I try again, or stop here?" if len(options) > 1 else "Please choose Stop here.")


def ask_resume(state: EventAgentState) -> dict[str, Any]:
    """Interrupt with where the work stands; nothing more is sent until the user chooses."""
    execution, writer = _execution(state), _writer()
    if writer is not None:
        failed = None
        if execution.failure:
            # the step that failed is the first one not done
            first = next((s for s in execution.steps if s.status != "done"), None)
            failed = (first.index, execution.failure) if first else None
        execution = execution.model_copy(update={"steps": steps_of(_plan(execution), execution.approval_id, writer.records, failed)})
    question = _question(execution)
    asked = f"{question.text}\n   Options: " + " | ".join(option.label for option in question.options)
    again = execution.rounds < MAX_ROUNDS
    text = "\n\n".join(filter(None, (state.get("notice") or "", render_pause(execution, can_retry=again), asked)))
    view = execution.model_dump()

    # LangGraph interrupt: pauses the workflow and persists state to the checkpointer
    reply = interrupt({
        "type": "execution",
        "questions": [question.model_dump()],
        "question": text,
        "approval_ref": execution.approval_id,
        "plan": state.get("event_plan"),
        "execution": view,
        "event_id": _event_id(execution),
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
        "execution": view,
        "decision": {"message": message, "answers": answers, "turn": turn},
        "notice": "",
        "restricted": [],
        "messages": [AIMessage(content=text), HumanMessage(content="\n".join(said))],
        "node_trace": ["ask_resume"],
    }


# -------------------------------------------------------------------------
# Node 6: apply_resume
# -------------------------------------------------------------------------
def apply_resume(state: EventAgentState) -> dict[str, Any]:
    """Act on the reply: only the offered option, only in the turn it was given."""
    execution = _execution(state)
    decision = state.get("decision") or {}

    def again(note: str, **extra: Any) -> dict[str, Any]:
        return {**_update("apply_resume", execution, "ask", note=note), **extra}

    if decision.get("turn") != current_turn():
        return again("Your last reply could not be completed. Please choose again.")
    message = (decision.get("message") or "").strip()
    answer = ((decision.get("answers") or {}).get(EXECUTION_QUESTION) or "").strip()
    chosen = _OPTION.match(answer)
    if chosen and chosen[2] == execution.approval_id and not message:
        if chosen[1] == "stop":
            return _update("apply_resume", execution, "stop", note="")
        if execution.rounds >= MAX_ROUNDS:
            return again("This has been tried as often as one conversation allows.")
        return _update("apply_resume", execution, "create_event", turn=current_turn(), rounds=execution.rounds + 1, note="", failure=None)

    refused = screen(message or answer).keys
    extra = {"notice": refusals(refused, language_of(message, answer)), "restricted": refused} if refused else {}
    return again(f"I have not acted on that: your event is still being created. {_CHOOSE}", **extra)


# -------------------------------------------------------------------------
# Node 7: stop_execution
# -------------------------------------------------------------------------
def stop_execution(state: EventAgentState) -> dict[str, Any]:
    """End without finishing, saying what is on the platform as far as it can be read back."""
    execution, writer = _execution(state), _writer()
    change: dict[str, Any] = {"note": "", "checked": False, "differences": ()}
    if writer is not None and writer.event_of(**_which(state, execution)):
        try:
            change |= {"differences": _read_back(state, execution, writer), "checked": True}
        except BackendError:
            pass  # reported as not read back
    return _update("stop_execution", execution, "end", "execution_stopped", status="stopped", **change)
