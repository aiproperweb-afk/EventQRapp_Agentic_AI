"""Compares what the platform holds with the approved plan, field by field. Only what is read back counts."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.schemas.execution import Difference, EventRecord, SessionRecord
from app.schemas.plan import EventPlan
from app.tools.custom.events import rsvp_closes
from app.utils.dates import clock_label, date_label

_NONE = "none"


def differences(plan: EventPlan, event: EventRecord, sessions: list[SessionRecord]) -> tuple[Difference, ...]:
    """Every way the stored event and sessions differ from the approved plan; empty when they match."""
    zone = ZoneInfo(plan.schedule.time_zone)

    def when(moment: datetime | None) -> str:
        if moment is None:
            return _NONE
        local = moment.astimezone(zone)
        return f"{date_label(local.date())}, {clock_label(local.time())}"

    found: list[Difference] = []

    def compare(what: str, approved: object, stored: object, shown: tuple[str, str] | None = None) -> None:
        if approved != stored:
            first, second = shown or (str(approved) or _NONE, str(stored) or _NONE)
            found.append(Difference(what=what, approved=first, found=second))

    def switch(on: bool) -> str:
        return "on" if on else "off"

    compare("Status", "PUBLISHED", event.status)
    compare("Event name", plan.title, event.title)
    compare("Description", (plan.description or plan.title).strip(), event.description.strip())
    type_name = " > ".join(filter(None, (plan.category.name, plan.category.subcategory)))
    compare("Type", (plan.category.category_id, plan.category.subcategory_id), (event.category_id, event.subcategory_id),
            (type_name, "a different type"))
    if plan.organizer:
        compare("Organizer", plan.organizer.organizer_id, event.organizer_id, (plan.organizer.name or "the planned organizer", "a different account"))
    compare("Location", plan.location.name, event.location.strip())
    compare("Host", plan.host.name, event.host_name.strip())
    compare("Contact number", plan.host.contact_number, event.contact_number.strip())
    compare("Starts", plan.schedule.start, event.schedule.start, (when(plan.schedule.start), when(event.schedule.start)))
    compare("Ends", plan.schedule.end, event.schedule.end, (when(plan.schedule.end), when(event.schedule.end)))
    compare("Invitations", plan.invitation_type, event.invitation_type)
    compare("RSVP", plan.rsvp.enabled, event.rsvp.enabled, (switch(plan.rsvp.enabled), switch(event.rsvp.enabled)))
    if plan.rsvp.enabled and event.rsvp.enabled:
        closes = rsvp_closes(plan)
        compare("RSVP closes", closes, event.rsvp.closes_at, (when(closes), when(event.rsvp.closes_at)))
    wanted, stored = plan.food_preference, event.food_preference
    compare("Food preference", wanted.enabled, stored.enabled, (switch(wanted.enabled), switch(stored.enabled)))
    if wanted.enabled and stored.enabled:
        compare("Food choices", list(wanted.options), list(stored.options), (", ".join(wanted.options), ", ".join(stored.options) or _NONE))

    def key(name: str) -> str:
        return name.strip().casefold()

    for session in plan.sessions:
        label = f"Session '{session.title}'"
        span = f"{when(session.start)} to {when(session.end)}"
        named = [s for s in sessions if key(s.name) == key(session.title)]
        if not named:
            found.append(Difference(what=label, approved=span, found="missing"))
            continue
        if len(named) > 1:
            found.append(Difference(what=label, approved="once", found=f"{len(named)} times"))
        if not any((s.schedule.start, s.schedule.end) == (session.start, session.end) for s in named):
            found.append(Difference(what=label, approved=span, found=f"{when(named[0].schedule.start)} to {when(named[0].schedule.end)}"))
    planned = {key(s.title) for s in plan.sessions}
    found.extend(
        Difference(what=f"Session '{s.name}'", approved="nothing", found=f"{when(s.schedule.start)} to {when(s.schedule.end)}")
        for s in sessions if key(s.name) not in planned
    )
    return tuple(found)
