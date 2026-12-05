"""The EventPlan: the single typed description of the event being planned.

Every material value says where it came from: given or chosen by the user, or set by the platform. The agent fills nothing in on its
own. The fields and limits mirror what the LGPSM backend and Add Event accept (title 50, description 180, location 50, a host and a 10-digit contact, at least one session
inside the event). The price per guest is the administrator's; it is shown, never chosen.
"""

from datetime import date, datetime, time, timedelta, tzinfo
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
from app.utils.dates import resolve_dates

TITLE_MIN_LENGTH = 3
TITLE_MAX_LENGTH = 50
DESCRIPTION_MAX_LENGTH = 180
LOCATION_MAX_LENGTH = 50
NAME_MAX_LENGTH = 100
SESSION_DESCRIPTION_MAX_LENGTH = 500
MAX_SESSIONS = 100
MAX_FOOD_OPTIONS = 50
# one food choice (the platform's limit on food preference options)
FOOD_OPTION_MAX_LENGTH = 30


class Source(StrEnum):
    USER = "user_confirmed"
    PLATFORM = "platform"


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_LENGTH)]
ProvenanceField = Literal[
    "title", "description", "category", "location", "date", "start_time", "end_time", "time_zone", "host_name", "contact_number",
    "invitation_type", "rsvp", "food_preference", "sessions", "expected_guests",
]
_ALWAYS_SOURCED = frozenset({
    "title", "category", "location", "date", "start_time", "end_time", "time_zone", "host_name", "contact_number", "invitation_type", "rsvp",
    "food_preference", "sessions",
})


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


class CardPlan(PlanModel):
    """The card design made for this kind of event."""

    card_id: str = Field(min_length=1)
    name: str = Field(min_length=1)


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


class FoodPlan(PlanModel):
    enabled: bool
    options: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=FOOD_OPTION_MAX_LENGTH)]] = Field(
        default_factory=list, max_length=MAX_FOOD_OPTIONS
    )

    @model_validator(mode="after")
    def choices_go_with_the_question(self) -> "FoodPlan":
        if self.enabled != bool(self.options):
            raise ValueError("A food preference needs the choices guests pick from, and only then are there choices.")
        return self


class SessionPlan(PlanModel):
    title: Name
    start: AwareDatetime
    end: AwareDatetime
    description: str | None = Field(default=None, max_length=SESSION_DESCRIPTION_MAX_LENGTH)

    @model_validator(mode="after")
    def times_are_ordered(self) -> "SessionPlan":
        if self.end <= self.start:
            raise ValueError(f"Session {self.title!r} must end after it starts.")
        return self


class BillingEstimate(PlanModel):
    """Information only: what sending the invitations would cost at the administrator's price."""

    currency: Literal["INR"] = "INR"
    # the most one guest can come to for this kind of invitation (the single rate on a backend without channel prices)
    rate_per_invitee: Decimal = Field(ge=0)
    channel_rates: dict[str, Decimal] | None = Field(default=None, exclude_if=lambda value: value is None)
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
    version: int = Field(default=3, ge=3)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH)]
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    category: CategoryPlan
    organizer: OrganizerPlan | None = None
    # left out when there is no card for this kind of event: the platform then uses its standard one
    card: CardPlan | None = Field(default=None, exclude_if=lambda value: value is None)
    location: LocationPlan
    host: HostPlan
    schedule: SchedulePlan
    invitation_type: Literal["DIGITAL", "PRINT", "BOTH"]
    rsvp: RsvpPlan
    food_preference: FoodPlan
    # the first session is the entry session the platform treats as primary
    sessions: list[SessionPlan] = Field(min_length=1, max_length=MAX_SESSIONS)
    requested_session_count: int | None = Field(default=None, gt=0)
    billing: BillingEstimate
    provenance: dict[ProvenanceField, Source]
    # things to know before creating the event (nothing here is a value the agent chose)
    notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent(self) -> "EventPlan":
        names = [s.title.lower() for s in self.sessions]
        if len(set(names)) != len(names):
            raise ValueError("Each session needs its own name.")
        for session in self.sessions:
            if session.start < self.schedule.start or session.end > self.schedule.end:
                raise ValueError(f"Session {session.title!r} must fall within the event's start and end.")
        if self.invitation_type == "PRINT" and (self.rsvp.enabled or self.food_preference.enabled):
            raise ValueError("A print-only event has no RSVP and no food preference.")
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
    """What the model may propose when asked for a description. Facts the user states are never taken from here."""

    description: str | None = Field(default=None, description="One or two sentences describing the event")


class SessionNameSuggestions(BaseModel):
    """What the model may propose when asked to suggest sessions: names only. Their times are shared out by rule."""

    names: list[str] = Field(default_factory=list, description="One short name per session, in order")


class PlanningError(BaseModel):
    """A problem that stopped planning, in a form the interface can show and the user can act on."""

    code: Literal["MISSING_REQUIREMENTS", "INVALID_REQUIREMENTS", "INVALID_PLAN"]
    message: str
    fields: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)


def read_clock(value: object) -> time | None:
    """A stored time ("18:00"), or None when it is not one."""
    try:
        return time.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def event_window(requirements: dict[str, Any], today: date, zone: tzinfo | None) -> tuple[datetime, datetime] | None:
    """The event's start and end, when the date and both times are known and readable."""
    dates = resolve_dates(str(requirements.get("date") or ""), today)
    start_time, end_time = read_clock(requirements.get("start_time")), read_clock(requirements.get("end_time"))
    if not (dates and start_time and end_time):
        return None
    last = dates.end + timedelta(days=1) if requirements.get("ends_next_day") else dates.end
    return datetime.combine(dates.start, start_time, tzinfo=zone), datetime.combine(last, end_time, tzinfo=zone)


def session_window(session: dict[str, Any], event_start: datetime, today: date) -> tuple[datetime, datetime] | None:
    """A session's start and end; its day is the one written with it, or the event's only day."""
    start_time, end_time = read_clock(session.get("start_time")), read_clock(session.get("end_time"))
    if not (start_time and end_time):
        return None
    day = event_start.date()
    if session.get("date"):
        written = resolve_dates(str(session["date"]), today)
        if not written:
            return None
        day = written.start
    return datetime.combine(day, start_time, tzinfo=event_start.tzinfo), datetime.combine(day, end_time, tzinfo=event_start.tzinfo)
