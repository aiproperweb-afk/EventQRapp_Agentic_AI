"""The EventPlan: the single typed description of the event being planned.

Every material value says where it came from: given or chosen by the user, or set by the platform. The agent fills nothing in on its
own. The fields and limits mirror what the LGPSM backend and Add Event accept (title 50, description 180, location 50, a host and a 10-digit contact, at least one session
inside the event). The price per invitation is the administrator's; it is shown, never chosen.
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
from app.utils.phone import is_valid_phone

TITLE_MIN_LENGTH = 3
TITLE_MAX_LENGTH = 50
DESCRIPTION_MAX_LENGTH = 180
LOCATION_MAX_LENGTH = 50
NAME_MAX_LENGTH = 100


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
    options: list[Name] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def choices_go_with_the_question(self) -> "FoodPlan":
        if self.enabled != bool(self.options):
            raise ValueError("A food preference needs the choices guests pick from, and only then are there choices.")
        return self


class SessionPlan(PlanModel):
    title: Name
    start: AwareDatetime
    end: AwareDatetime
    description: str | None = Field(default=None, max_length=500)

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
    version: int = Field(default=3, ge=3)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=TITLE_MIN_LENGTH, max_length=TITLE_MAX_LENGTH)]
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX_LENGTH)
    category: CategoryPlan
    organizer: OrganizerPlan | None = None
    location: LocationPlan
    host: HostPlan
    schedule: SchedulePlan
    invitation_type: Literal["DIGITAL", "PRINT", "BOTH"]
    rsvp: RsvpPlan
    food_preference: FoodPlan
    # the first session is the entry session the platform treats as primary
    sessions: list[SessionPlan] = Field(min_length=1)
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


class PlanningError(BaseModel):
    """A problem that stopped planning, in a form the interface can show and the user can act on."""

    code: Literal["MISSING_REQUIREMENTS", "INVALID_REQUIREMENTS", "INVALID_PLAN"]
    message: str
    fields: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)


def requirement_problems(requirements: dict[str, Any], now: datetime, rsvp_offered: bool = True) -> dict[str, str]:
    """Values the user gave that no plan can use, by detail, each with the reason (the conversation asks for them again)."""
    problems: dict[str, str] = {}
    title = str(requirements.get("title") or "").strip()
    if title and not TITLE_MIN_LENGTH <= len(title) <= TITLE_MAX_LENGTH:
        problems["title"] = f"The event name needs {TITLE_MIN_LENGTH} to {TITLE_MAX_LENGTH} characters."
    if len(str(requirements.get("location") or "").strip()) > LOCATION_MAX_LENGTH:
        problems["location"] = f"The location can be at most {LOCATION_MAX_LENGTH} characters."
    if len(str(requirements.get("host_name") or "").strip()) > NAME_MAX_LENGTH:
        problems["host_name"] = f"The host name can be at most {NAME_MAX_LENGTH} characters."
    if len(str(requirements.get("description") or "").strip()) > DESCRIPTION_MAX_LENGTH:
        problems["description"] = f"The description can be at most {DESCRIPTION_MAX_LENGTH} characters."
    contact = requirements.get("contact_number")
    if contact and not is_valid_phone(str(contact)):
        problems["contact_number"] = "The contact number needs 10 digits."
    problems.update(_schedule_problems(requirements, now))
    if not rsvp_offered or requirements.get("invitation_type") == "PRINT":
        problems.pop("rsvp_last_date", None)  # nobody is asked to respond, so the date does not matter
    return problems


def event_window(requirements: dict[str, Any], today: date, zone: tzinfo | None) -> tuple[datetime, datetime] | None:
    """The event's start and end, when the date and both times are known and readable."""
    dates = resolve_dates(str(requirements.get("date") or ""), today)
    start_time, end_time = requirements.get("start_time"), requirements.get("end_time")
    if not (dates and start_time and end_time):
        return None
    last = dates.end + timedelta(days=1) if requirements.get("ends_next_day") else dates.end
    return (
        datetime.combine(dates.start, time.fromisoformat(start_time), tzinfo=zone),
        datetime.combine(last, time.fromisoformat(end_time), tzinfo=zone),
    )


def session_window(session: dict[str, Any], event_start: datetime, today: date) -> tuple[datetime, datetime] | None:
    """A session's start and end; its day is the one written with it, or the event's only day."""
    if not (session.get("start_time") and session.get("end_time")):
        return None
    day = event_start.date()
    if session.get("date"):
        written = resolve_dates(str(session["date"]), today)
        if not written:
            return None
        day = written.start
    return (
        datetime.combine(day, time.fromisoformat(session["start_time"]), tzinfo=event_start.tzinfo),
        datetime.combine(day, time.fromisoformat(session["end_time"]), tzinfo=event_start.tzinfo),
    )


def _schedule_problems(requirements: dict[str, Any], now: datetime) -> dict[str, str]:
    problems: dict[str, str] = {}
    phrase = requirements.get("date")
    if not phrase:
        return problems
    dates = resolve_dates(str(phrase), now.date())
    if dates is None:
        return {"date": f"I could not read '{phrase}' as a date."}
    if dates.start < now.date():
        return {"date": f"'{phrase}' has already passed."}
    start_time = requirements.get("start_time")
    if start_time and datetime.combine(dates.start, time.fromisoformat(start_time), tzinfo=now.tzinfo) <= now:
        problems["start_time"] = f"{start_time} on that day has already passed."

    window = event_window(requirements, now.date(), now.tzinfo)
    if window and window[1] <= window[0]:
        problems["end_time"] = "The end must be after the start. If it ends the next day, write for example \"1am next day\"."

    last = requirements.get("rsvp_last_date")
    if last and requirements.get("rsvp"):
        answered = resolve_dates(str(last), now.date())
        ends = window[1].date() if window else dates.end
        if answered is None:
            problems["rsvp_last_date"] = f"I could not read '{last}' as a date."
        elif not now.date() <= answered.start <= ends:
            problems["rsvp_last_date"] = "The last date to respond must be between today and the end of the event."

    sessions = requirements.get("sessions") or []
    if window and requirements.get("session_choice") == "MULTIPLE":
        several_days = dates.end > dates.start
        for session in sessions:
            times = session_window(session, window[0], now.date())
            if times is None:
                continue
            name = session.get("name")
            if several_days and not session.get("date"):
                problems["sessions"] = f"The event has several days: give the date of session '{name}'."
            elif times[1] <= times[0]:
                problems["sessions"] = f"Session '{name}' must end after it starts."
            elif times[0] < window[0] or times[1] > window[1]:
                problems["sessions"] = f"Session '{name}' is outside the event's start and end."
    return problems
