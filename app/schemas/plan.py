"""The EventPlan: the single typed description of the event being planned.

Every material value says where it came from: written by the user, or suggested by the agent. The fields and limits mirror what the
LGPSM backend and Add Event accept (title 50, description 180, location 50, a host and a 10-digit contact, at least one session
inside the event). The price per invitation is the administrator's; it is shown, never chosen.
"""

from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.services.billing_rates import GstSource, RateSource
from app.utils.dates import resolve_dates, resolve_times
from app.utils.phone import is_valid_phone

TITLE_MIN_LENGTH = 3
TITLE_MAX_LENGTH = 50
DESCRIPTION_MAX_LENGTH = 180
LOCATION_MAX_LENGTH = 50
NAME_MAX_LENGTH = 100


class Source(StrEnum):
    USER = "user_confirmed"
    SUGGESTED = "suggested"


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)]
ProvenanceField = Literal[
    "title", "description", "category", "location", "date", "start_time", "end_time", "time_zone", "host_name", "contact_number",
    "invitation_type", "rsvp", "expected_guests",
]
_ALWAYS_SOURCED = frozenset({"title", "category", "location", "date", "start_time", "end_time", "time_zone", "host_name", "contact_number", "invitation_type", "rsvp"})


class PlanModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CategoryPlan(PlanModel):
    name: Name
    category_id: str | None = None
    subcategory: Name | None = None
    subcategory_id: str | None = None
    status: Literal["unresolved", "resolved"] = "unresolved"

    @model_validator(mode="after")
    def resolved_needs_an_id(self) -> "CategoryPlan":
        if (self.status == "resolved") != bool(self.category_id):
            raise ValueError("A category is resolved exactly when it has a category_id from the platform's catalogue.")
        if bool(self.subcategory_id) != bool(self.subcategory) or (self.subcategory_id and not self.category_id):
            raise ValueError("A subcategory has both its name and id, inside a resolved category.")
        return self


class OrganizerPlan(PlanModel):
    """Whose event it is (set from the sign-in, or by an administrator choosing an organizer)."""

    organizer_id: str = Field(min_length=1)
    name: str | None = None


class LocationPlan(PlanModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=LOCATION_MAX_LENGTH)]


class HostPlan(PlanModel):
    name: Name
    contact_number: Annotated[str, StringConstraints(pattern=r"^\d{10}$")]


class SchedulePlan(PlanModel):
    start: AwareDatetime
    end: AwareDatetime
    time_zone: str

    @model_validator(mode="after")
    def ordered_in_a_real_zone(self) -> "SchedulePlan":
        try:
            ZoneInfo(self.time_zone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone {self.time_zone!r}.") from exc
        if self.end <= self.start:
            raise ValueError("The event must end after it starts.")
        return self


class RsvpPlan(PlanModel):
    enabled: bool
    last_date: date | None = None

    @model_validator(mode="after")
    def a_last_date_goes_with_rsvp(self) -> "RsvpPlan":
        if self.enabled != (self.last_date is not None):
            raise ValueError("RSVP needs a last date to answer, and only RSVP has one.")
        return self


class SessionPlan(PlanModel):
    title: Name
    start: AwareDatetime
    end: AwareDatetime
    description: str | None = Field(default=None, max_length=500)
    source: Source
    time_source: Source

    @model_validator(mode="after")
    def times_are_ordered(self) -> "SessionPlan":
        if self.end <= self.start:
            raise ValueError(f"Session {self.title!r} must end after it starts.")
        return self


class BillingEstimate(PlanModel):
    """Information only: what sending the invitations would cost at the administrator's price."""

    currency: Literal["INR"] = "INR"
    rate_per_invitee: Decimal = Field(ge=0)
    gst_percent: Decimal = Field(ge=0, le=50)
    rate_source: RateSource
    gst_source: GstSource
    expected_guests: int | None = Field(default=None, gt=0)
    subtotal: Decimal | None = None
    gst: Decimal | None = None
    total: Decimal | None = None

    @model_validator(mode="after")
    def amounts_go_with_a_guest_count(self) -> "BillingEstimate":
        if any((value is None) != (self.expected_guests is None) for value in (self.subtotal, self.gst, self.total)):
            raise ValueError("Amounts are given exactly when the number of guests is known.")
        return self


class EventPlan(PlanModel):
    version: int = Field(default=2, ge=2)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH)]
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    category: CategoryPlan
    organizer: OrganizerPlan | None = None
    location: LocationPlan
    host: HostPlan
    schedule: SchedulePlan
    invitation_type: Literal["DIGITAL", "PRINT", "BOTH"]
    rsvp: RsvpPlan
    # the first session is the entry session the platform treats as primary
    sessions: list[SessionPlan] = Field(min_length=1)
    requested_session_count: int | None = Field(default=None, gt=0)
    billing: BillingEstimate
    provenance: dict[ProvenanceField, Source]
    assumptions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> "EventPlan":
        names = [s.title.lower() for s in self.sessions]
        if len(set(names)) != len(names):
            raise ValueError("Each session needs its own name.")
        for session in self.sessions:
            if session.start < self.schedule.start or session.end > self.schedule.end:
                raise ValueError(f"Session {session.title!r} must fall within the event's start and end.")
        if self.invitation_type == "PRINT" and self.rsvp.enabled:
            raise ValueError("A print-only event has no RSVP.")
        if self.rsvp.last_date and self.rsvp.last_date > self.schedule.end.date():
            raise ValueError("The RSVP last date must not be after the event ends.")
        needed = set(_ALWAYS_SOURCED)
        if self.description is not None:
            needed.add("description")
        if self.billing.expected_guests is not None:
            needed.add("expected_guests")
        missing = needed - set(self.provenance)
        if missing:
            raise ValueError(f"The source of these values is not recorded: {', '.join(sorted(missing))}.")
        return self


class PlanSuggestions(BaseModel):
    """What the model may propose while refining a draft. Facts the user states are never taken from here."""

    description: str | None = Field(default=None, description="One or two sentences describing the event")


class PlanningError(BaseModel):
    """A problem that stopped planning, in a form the interface can show and the user can act on."""

    code: Literal["MISSING_REQUIREMENTS", "INVALID_REQUIREMENTS", "INVALID_PLAN"]
    message: str
    fields: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)


def requirement_problems(requirements: dict[str, Any], now: datetime, default_start: str) -> dict[str, str]:
    """Values the user gave that no plan can use, by field, each with the reason (asked about again by the conversation)."""
    problems: dict[str, str] = {}
    title = str(requirements.get("title") or "").strip()
    if title and not TITLE_MIN_LENGTH <= len(title) <= TITLE_MAX_LENGTH:
        problems["title"] = f"The event name needs {TITLE_MIN_LENGTH} to {TITLE_MAX_LENGTH} characters."
    if len(str(requirements.get("location") or "").strip()) > LOCATION_MAX_LENGTH:
        problems["location"] = f"The location can be at most {LOCATION_MAX_LENGTH} characters."
    if len(str(requirements.get("host_name") or "").strip()) > NAME_MAX_LENGTH:
        problems["host_name"] = f"The host name can be at most {NAME_MAX_LENGTH} characters."
    contact = requirements.get("contact_number")
    if contact and not is_valid_phone(str(contact)):
        problems["contact_number"] = "The contact number needs 10 digits."

    phrase = requirements.get("date")
    if phrase:
        dates = resolve_dates(str(phrase), now.date())
        times = resolve_times(str(requirements.get("time") or ""))
        start_time = times[0] if times else time.fromisoformat(default_start)
        if dates is None:
            problems["date"] = f"I could not read '{phrase}' as a date."
        elif datetime.combine(dates.start, start_time, tzinfo=now.tzinfo) <= now:
            problems["date"] = f"'{phrase}' at {start_time:%H:%M} has already passed."
    return problems
