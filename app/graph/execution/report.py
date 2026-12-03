"""What the user is told while and after the approved plan is carried out. Written by code from the steps and what was read back.

A step the platform confirmed is only called created; the result is called checked when it has been read back.
"""

from app.schemas.execution import Execution, ExecutionStep
from app.schemas.plan import EventPlan
from app.services.privacy import mask_event_id

_STATE = {"pending": "not started", "done": "created", "failed": "not created", "unknown": "not confirmed (it may have been created)"}


def _lines(steps: tuple[ExecutionStep, ...]) -> str:
    return "\n".join(f"- {step.label}: {_STATE[step.status]}" for step in steps)


def _next_steps(plan: EventPlan) -> str:
    send = {
        "DIGITAL": "send the invitations (e-mail is free; WhatsApp is billed and paid before it is sent)",
        "PRINT": "pay for and download the printed cards",
        "BOTH": "send the invitations (e-mail is free; WhatsApp is billed) and download the printed cards (billed)",
    }[plan.invitation_type]
    return (
        f"Next, in the app: open the event, check its card design and entry rules, add your guests, then {send}. "
        "Guests have received nothing yet."
    )


def _differences(execution: Execution) -> str:
    return "\n".join(f"- {d.what}: approved: {d.approved}; on the platform: {d.found}" for d in execution.differences)


def render_pause(execution: Execution, *, can_retry: bool = True) -> str:
    """Why the work is waiting, where each step stands, and what trying again does."""
    failure = execution.failure
    event = execution.steps[0] if execution.steps else None
    if failure is None:
        opening = "Creating your event was interrupted."
    elif all(step.status == "done" for step in execution.steps):
        opening = f"Everything was sent, but I could not read it back to check it. {failure.message}"
    elif event and event.status == "done":
        opening = f"Your event is only partly created. {failure.message}"
    elif event and event.status == "unknown":
        opening = f"I could not confirm that your event was created. {failure.message}"
    else:
        opening = f"I could not create your event. {failure.message}"
    keeps = "Trying again continues with what is left; what is already created is kept." if can_retry else ""
    parts = [execution.note, opening, _lines(execution.steps), keeps]
    return "\n\n".join(filter(None, parts))


def render_result(plan: EventPlan, execution: Execution) -> str:
    """The end of the work: what is on the platform, as far as it could be read back."""
    event = execution.steps[0] if execution.steps else None
    event_id = event.result_id if event and event.status == "done" else None
    masked_id = mask_event_id(event_id)
    if execution.status == "completed":
        sessions = ", ".join(s.title for s in plan.sessions)
        return (
            f"Your event '{plan.title}' is created. I read it back and it matches the plan you approved, with its "
            f"session{'s' if len(plan.sessions) > 1 else ''}: {sessions}.\nEvent id: {masked_id}\n\n{_next_steps(plan)}"
        )
    if execution.status == "completed_with_differences":
        return (
            f"Your event '{plan.title}' is on the platform, but it differs from the plan you approved:\n{_differences(execution)}\n"
            f"Event id: {masked_id}\nPlease correct it in the app before inviting anyone.\n\n{_next_steps(plan)}"
        )
    # stopped before everything was created and checked
    reason = execution.failure.message if execution.failure else ""
    if not event_id:
        if event and event.status == "unknown":
            return "\n\n".join(filter(None, (
                "I have stopped. The event may have been created: check your events in the app before creating it again.", reason,
            )))
        return "\n\n".join(filter(None, ("I have stopped. Nothing was created.", reason, "To start again, say what event you want to create.")))
    opening = f"I have stopped before finishing. Your event '{plan.title}' is on the platform.\nEvent id: {masked_id}"
    if not execution.checked:
        seen = f"I could not read it back, so check it in the app. As far as I know:\n{_lines(execution.steps)}"
    elif execution.differences:
        seen = f"I read it back. Compared with the plan you approved:\n{_differences(execution)}"
    else:
        seen = "I read it back and it matches the plan you approved."
    late = "A session that was not confirmed may still appear." if any(s.status == "unknown" for s in execution.steps) else ""
    complete = execution.checked and not execution.differences
    close = _next_steps(plan) if complete else "Put it right in the app before inviting anyone."
    return "\n\n".join(filter(None, (opening, reason, seen, late, close)))
