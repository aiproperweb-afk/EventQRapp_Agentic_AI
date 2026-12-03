"""A task on an existing event: work out what is needed, ask for it, show exactly what will change, and do it only on that "Yes".

work -> ask (a pause for answers) -> work ... -> confirm (a pause) -> perform. The confirmation names one set of calls by a new id,
and a "Yes" counts only in the turn that gave it (see `app/utils/turn.py`), so a replayed reply never writes anything.
Nothing here calls a model, and nothing typed during a task is added to the conversation's messages.
"""

import re
from dataclasses import asdict
from typing import Any
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.graph.conversation.nodes import REQUEST_LIKE
from app.graph.manage.actions import SKIP, Ask, Confirm, Stop, Task, plan_task, question
from app.graph.manage.understand import person_in, understand
from app.graph.state import EventAgentState
from app.services.platform import current_platform
from app.services.policy import refusals, screen
from app.services.policy_indic import language_of
from app.tools.custom.backend import BackendError
from app.utils.turn import current_turn, renew_hold

# how many questions one task may ask before it gives up
MAX_ROUNDS = 12
CONFIRM = "task_confirm"
_STOP = re.compile(r"^\W*(?:stop|never ?mind|forget it|leave it|no thanks?|cancel (?:that|this task)|do ?n[o']t(?: do (?:it|that))?)\W*$", re.IGNORECASE)
_YES_NO = re.compile(r"^(?P<what>do|drop):(?P<id>[0-9a-f-]{36})$")
_NOTHING = "Nothing was changed."


def _done(state: EventAgentState, text: str, node: str, **extra: Any) -> dict[str, Any]:
    task = {**(state.get("manage") or {}), "step": "end", "message": text}
    return {"manage": task, "status": "task_done", "node_trace": [node], **extra}


def work(state: EventAgentState) -> dict[str, Any]:
    """Read what the task needs and decide the next step. Reads only."""
    held = state.get("manage") or {}
    task = Task(
        action=held["action"], values=dict(held.get("values") or {}), changes=dict(held.get("changes") or {}),
        text=held.get("text") or "", event_id=held.get("event_id"), focus=state.get("focus_event_id"),
    )
    plan = plan_task(task, current_platform())
    kept = {**held, **{k: v for k, v in asdict(task).items() if k != "focus"}}
    if isinstance(plan, Stop):
        return _done({**state, "manage": kept}, plan.text, "work", focus_event_id=task.event_id or state.get("focus_event_id"))
    if (held.get("rounds") or 0) >= MAX_ROUNDS:
        return _done({**state, "manage": kept}, f"I could not get what this needs. {_NOTHING}", "work")
    if isinstance(plan, Ask):
        kept.update(step="ask", note=plan.note, questions=[q.model_dump() for q in plan.questions])
    else:
        assert isinstance(plan, Confirm)
        kept.update(step="confirm", confirm={**asdict(plan), "id": str(uuid4())})
    return {"manage": kept, "status": "needs_input", "node_trace": ["work"]}


def _pause(state: EventAgentState, lead: str, questions: list[dict[str, Any]]) -> tuple[str, dict[str, str], str | None]:
    """Interrupt with the questions; returns the typed message, the answers, and the turn that gave them."""
    notice = state.get("notice") or ""
    lines = []
    for number, asked in enumerate(questions, start=1):
        lines.append(f"{number}. {asked['text']}")
        if asked["options"]:
            lines.append("   Options: " + " | ".join(option["label"] for option in asked["options"]))
    intro = lead or "I'd be happy to help with that! Could you share a few quick details?"
    text = "\n\n".join(filter(None, (notice, intro, "\n".join(lines))))
    reply = interrupt({"type": "missing_information", "questions": questions, "question": text, "missing_fields": [q["id"] for q in questions]})
    if not isinstance(reply, dict):
        return str(reply), {}, current_turn()
    return str(reply.get("message") or "").strip(), {str(k): str(v).strip() for k, v in (reply.get("answers") or {}).items()}, reply.get("turn")


def _screened(message: str, answers: dict[str, str]) -> tuple[str, str]:
    """A typed reply that asks for something not permitted is not used."""
    found = screen(message)
    if found.topics and (REQUEST_LIKE.search(message) or answers):
        return "", refusals(found.keys, language_of(message))
    return message, ""


def ask(state: EventAgentState) -> dict[str, Any]:
    held = state["manage"]
    message, answers, _ = _pause(state, held.get("note") or "", held["questions"])
    message, notice = _screened(message, answers)
    rounds = (held.get("rounds") or 0) + 1
    base = {"notice": notice, "restricted": [], "node_trace": ["ask"]}
    if _STOP.match(message):
        return {**base, **_done(state, _NOTHING, "ask")}
    asked = [q["id"] for q in held["questions"]]
    # a new name or description is taken as written, whatever words it holds ("Cancel Culture Summit")
    if message and asked not in (["new_title"], ["new_description"]) and (other := understand(message)) and other["action"] != held["action"]:
        return {**base, "manage": {**other, "text": message, "step": "work"}, "status": "needs_input", "focus_event_id": held.get("event_id") or state.get("focus_event_id")}
    values = dict(held.get("values") or {})
    values.update({name: value for name, value in answers.items() if name in asked})
    if message:
        if len(asked) == 1 and asked[0] not in answers:
            # "skip" and an option's own words stand for the option
            options = held["questions"][0]["options"]
            values[asked[0]] = next((o["value"] for o in options if message.casefold() in (o["value"].casefold(), o["label"].casefold())), message)
        else:
            values.update({name: value for name, value in person_in(message).items() if name in asked and name not in answers})
    values = {name: (SKIP if value.casefold() in ("skip", "none") and name.startswith("person_") else value) for name, value in values.items()}
    return {**base, "manage": {**held, "values": values, "rounds": rounds, "step": "work"}}


def confirm(state: EventAgentState) -> dict[str, Any]:
    held = state["manage"]
    wanted = held["confirm"]
    identifier = wanted["id"]
    if wanted["typed"]:
        asked = question(CONFIRM, "Confirm", f'To delete it, type the event\'s name exactly: {wanted["typed"]}', [(f"drop:{identifier}", "Keep the event")])
    else:
        asked = question(CONFIRM, "Confirm", "Shall I do this?", [(f"do:{identifier}", "Yes, do it"), (f"drop:{identifier}", "No")], custom=False)
    message, answers, turn = _pause(state, wanted["summary"], [asked.model_dump()])
    message, notice = _screened(message, answers)
    given = answers.get(CONFIRM) or message
    base = {"notice": notice, "restricted": [], "node_trace": ["confirm"]}
    option = _YES_NO.match(given)
    if wanted["typed"]:
        agreed = given == wanted["typed"]
        refused = bool(option and option["what"] == "drop") or bool(_STOP.match(given))
    else:
        # the button of this very confirmation, or a plain yes typed to it
        agreed = bool(option and option["what"] == "do" and option["id"] == identifier) or bool(re.fullmatch(r"(?i)\W*(?:yes(?:,? do it)?|confirm)\W*", given))
        refused = bool(option and option["what"] == "drop") or bool(_STOP.match(given)) or bool(re.fullmatch(r"(?i)\W*no\W*", given))
    if agreed:
        return {**base, "manage": {**held, "step": "perform", "turn": turn}}
    if refused:
        return {**base, **_done(state, _NOTHING, "confirm")}
    if message and (other := understand(message)):
        return {**base, "manage": {**other, "text": message, "event_id": held.get("event_id") if other["action"] == held["action"] else None, "step": "work"}, "focus_event_id": held.get("event_id")}
    again = "That is not the event's name." if wanted["typed"] and given else "Please answer Yes or No." if given else ""
    return {**base, "notice": notice or again, "manage": {**held, "step": "confirm"}}


def perform(state: EventAgentState) -> dict[str, Any]:
    """Make the confirmed calls, in order, once each."""
    held = state["manage"]
    wanted = held["confirm"]
    if held.get("turn") != current_turn():
        # a "Yes" from an earlier turn that did not get this far: ask again
        return {"manage": {**held, "step": "confirm"}, "node_trace": ["perform"]}
    platform = current_platform()
    if platform.user is None:
        return _done(state, f"Sign in to do this. {_NOTHING}", "perform")
    made = 0
    try:
        for call in wanted["calls"]:
            renew_hold()
            platform.client.change(call["method"], call["path"], call.get("body"), headers=call.get("headers"))  # type: ignore[attr-defined]
            made += 1
    except BackendError as exc:
        if held["action"] == "add_staff" and exc.status == 502:
            # POST /api/users answers 502 only after removing the account again, when the sign-in e-mail could not be sent
            text = "The system user was not added: their sign-in e-mail could not be sent. Please try again later."
        elif exc.may_have_happened:
            text = f"I got no clear answer, so I do not know whether it was saved. Please check in the app before trying again. {exc.message}"
        elif made:
            text = f"Only part of it was done: the rest failed. {exc.message} Please check the event in the app."
        else:
            text = f"{_NOTHING} {exc.message}"
        return _done(state, text, "perform", focus_event_id=held.get("event_id"))
    deleted = held["action"] == "delete_event"
    return _done(state, wanted["done"], "perform", focus_event_id=None if deleted else held.get("event_id") or state.get("focus_event_id"))


def _next(state: EventAgentState) -> str:
    step = (state.get("manage") or {}).get("step")
    return END if step in (None, "end") else step


def build_manage_graph(checkpointer=None):
    graph = StateGraph(EventAgentState)
    steps = {"work": work, "ask": ask, "confirm": confirm, "perform": perform}
    for name, node in steps.items():
        graph.add_node(name, node)
    graph.add_edge(START, "work")
    for name in steps:
        graph.add_conditional_edges(name, _next, [*steps, END])
    return graph.compile(checkpointer=checkpointer)
