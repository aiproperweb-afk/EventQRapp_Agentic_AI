"""Creating the approved event, and reading it back.

`create_event` sends `Idempotency-Key`, the same for the same approval, so the backend answers a repeat with the first result. Its
records are kept for 24 hours; the agent's own record is kept for good, and stops an unanswered request from being sent again
after that.
"""

from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field

from app.graph.review.approvals import ApprovalRequiredError
from app.schemas.execution import ID_PATTERN, EventRecord, EventWritten
from app.schemas.plan import EventPlan
from app.schemas.tools import ToolModel
from app.tools.custom.backend import BackendError
from app.tools.custom.writing import WriteError, Writer, understood
from app.utils.idempotency import event_key

EVENTS = "/api/v1/events"
# the backend forgets a key after 24 hours; a margin is kept
KEY_LIFETIME = timedelta(hours=23)
# Add Event's name for the one food question
FOOD_QUESTION = "Dietary Preference"


class _Created(ToolModel):
    event_id: str = Field(alias="eventId", pattern=ID_PATTERN)


def utc(moment: datetime) -> str:
    """A moment as the backend's validators take it: UTC, ending in Z."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def rsvp_closes(plan: EventPlan) -> datetime:
    """The platform keeps a moment and the user chose a day: the end of that day, but never after the event ends."""
    assert plan.rsvp.last_date is not None
    end_of_day = datetime.combine(plan.rsvp.last_date, time(23, 59), tzinfo=ZoneInfo(plan.schedule.time_zone))
    return min(end_of_day, plan.schedule.end)


def event_payload(plan: EventPlan, *, as_admin: bool) -> dict[str, Any]:
    """The body of `createEventSchema` for an approved plan, with what Add Event sends for what the plan does not ask.

    The card made for this kind of event is sent when there is one. No banner, logo or price is sent: without a card the platform uses its standard one, and it applies the administrator's price.
    """
    category, food = plan.category, plan.food_preference
    body: dict[str, Any] = {
        "title": plan.title,
        # the backend would write its own placeholder if this were left out; Add Event uses the title
        "description": plan.description or plan.title,
        "categoryId": category.category_id,
        **({"subcategoryId": category.subcategory_id} if category.subcategory_id else {}),
        "format": "PHYSICAL",
        "location": {"address": plan.location.name},
        "hostName": plan.host.name,
        "contactNumber": plan.host.contact_number,
        "schedule": {"start": utc(plan.schedule.start), "end": utc(plan.schedule.end)},
        "invitationType": plan.invitation_type,
        "rsvp": {
            "enabled": plan.rsvp.enabled,
            **({"acceptanceLastDate": utc(rsvp_closes(plan))} if plan.rsvp.enabled else {}),
            "allowAllInvited": True, "allowNotResponded": False, "allowDeclined": False,
        },
        "dietaryPreference": (
            {"enabled": True, "title": FOOD_QUESTION, "options": list(food.options)} if food.enabled else {"enabled": False, "options": []}
        ),
        "cardInfo": {"primary": None, "secondary": None},
        "cardDisplay": {"title": True, "qr": True, "dateTime": True, "location": True, "inviteeName": False},
        "media": {"logoKey": ""},
    }
    if plan.card:
        body["templateId"] = plan.card.card_id
    if as_admin:
        organizer = plan.organizer.organizer_id if plan.organizer else None
        if not organizer:
            raise WriteError("NO_ORGANIZER", "The plan does not say whose event it is.")
        body |= {"organizerIds": [organizer], "organizerId": organizer}
    return body


def _unknown(reason: str) -> WriteError:
    return WriteError(
        "OUTCOME_UNKNOWN",
        f"An earlier attempt to create this event got no answer, and {reason} Check in the app whether the event is there.",
        may_have_happened=True,
    )


def create_event(writer: Writer, *, thread_id: str, approval_id: str) -> EventWritten:
    """Create the event of an approved plan, once. Calling it again returns the same event."""
    try:
        plan = writer.approved_plan(thread_id, approval_id)
    except ApprovalRequiredError as exc:
        # refused all the same, but "not approved" alone would suggest that nothing is there
        if writer.event_unanswered(thread_id, approval_id):
            raise _unknown(f"it cannot be repeated: {exc}") from None
        raise
    if not plan.category.category_id:
        # the backend would file it under "General" without saying so
        raise WriteError("NO_CATEGORY", "The plan's event type is not matched to the platform's list.")
    body = event_payload(plan, as_admin=writer.platform.user.role == "ADMIN")

    key = event_key(approval_id)
    claim = writer.records.claim(writer.record_of(key, thread_id, approval_id))
    if claim == "done":
        return EventWritten(event_id=writer.created_event(thread_id, approval_id), outcome="already_recorded")
    if claim == "unfinished" and writer.now() - writer.records.get(key)["first_attempt_at"] >= KEY_LIFETIME:
        raise _unknown("it is too old to repeat safely.")
    writer.records.sending(key, writer.now())
    try:
        data = writer.client.post(EVENTS, body, idempotency_key=key)
    except BackendError as exc:
        # forgotten only when this was the first attempt and it certainly made nothing
        if claim == "new" and not exc.may_have_happened:
            writer.records.refused(key, writer.now())
        # whatever this attempt was told, an earlier unanswered one may have made the event
        exc.may_have_happened = exc.may_have_happened or claim == "unfinished"
        raise
    event_id = understood(_Created, data, "the new event", written=True).event_id
    writer.records.done(key, event_id, writer.now())
    return EventWritten(event_id=event_id, outcome="created")


def get_event(writer: Writer, *, thread_id: str, approval_id: str) -> EventRecord:
    """The event this approved plan created, as the platform holds it now. No other event can be asked for."""
    event_id = writer.created_event(thread_id, approval_id)
    event = understood(EventRecord, writer.client.get(f"{EVENTS}/{event_id}"), "the event")
    if event.event_id != event_id:
        raise WriteError("BAD_RESPONSE", "The LGPSM server answered about a different event.")
    return event
