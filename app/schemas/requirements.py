"""Event requirement and intent data schemas for Phase 4 Conversation Subgraph."""

import re
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class IntentCategory(str, Enum):
    """Supported intent categories in the conversation subgraph."""

    CREATE_EVENT = "CREATE_EVENT"
    UPDATE_EVENT = "UPDATE_EVENT"
    MANAGE_SESSIONS = "MANAGE_SESSIONS"
    GENERAL_QUERY = "GENERAL_QUERY"


class IntentOutput(BaseModel):
    """Structured LLM output for intent detection."""

    intent: IntentCategory = Field(
        description="The detected user intent category."
    )
    confidence: float = Field(
        default=1.0,
        ge=0.0,
        le=1.0,
        description="Confidence score between 0.0 and 1.0.",
    )
    reasoning: str | None = Field(
        default=None,
        description="Brief explanation of why this intent was chosen.",
    )


class SessionRequirement(BaseModel):
    """Specification for an individual event session."""

    name: str = Field(description="Name or title of the session")
    date: str | None = Field(default=None, description="The day of the session, for an event of several days")
    start_time: str | None = Field(
        default=None, description="Start date/time of the session"
    )
    end_time: str | None = Field(
        default=None, description="End date/time of the session"
    )
    description: str | None = Field(
        default=None, description="Short summary of session contents"
    )


# every detail the assistant needs an answer for, in the order it asks. Nothing here is filled in on the user's behalf.
QUESTION_ORDER = (
    "organizer", "title", "category", "subcategory", "date", "start_time", "end_time", "location", "host_name", "contact_number",
    "invitation_type", "card", "rsvp", "rsvp_last_date", "food", "food_options", "session_choice", "sessions", "sessions_confirm", "session_order", "expected_guests",
    "description", "description_confirm",
)
_ALWAYS_ASKED = ("title", "category", "date", "start_time", "end_time", "location", "host_name", "contact_number", "invitation_type")
_TEXT_FIELDS = (
    "title", "category", "subcategory", "date", "start_time", "end_time", "location", "host_name", "contact_number",
    "rsvp_last_date", "organizer_name", "description",
)
_MERGED = (
    *_TEXT_FIELDS, "expected_guests", "session_count", "invitation_type", "rsvp", "food", "session_choice", "description_choice",
    "description_suggestion", "category_id", "subcategory_id", "organizer_id", "card_choice", "card_id", "card_name",
)


class EventRequirements(BaseModel):
    """What the user has told the assistant about the event. An empty field is asked for; it is never guessed.

    The details the LGPSM Add Event form uses. There is no ticket price and no capacity: WhatsApp invitations and printed cards are
    billed per guest at a rate only the administrator sets (email invitations are free).
    """

    title: str | None = Field(default=None, description="Title or name of the event")
    category: str | None = Field(default=None, description="Event category or type, e.g. Conference, Workshop, Concert, Meetup")
    subcategory: str | None = Field(default=None, description="The kind of event within the category")
    date: str | None = Field(default=None, description="Date or date range of the event, as the user wrote or chose it")
    start_time: str | None = Field(default=None, description="Start time")
    end_time: str | None = Field(default=None, description="End time")
    ends_next_day: bool = Field(default=False, description="The user said the end time is on the following day")
    location: str | None = Field(default=None, description="City, venue, or geographic location")
    host_name: str | None = Field(default=None, description="The host named on the invitations")
    contact_number: str | None = Field(default=None, description="The host's phone number for guests")
    expected_guests: int | None = Field(default=None, gt=0, description="How many guests are expected (used only to estimate the cost)")
    expected_guests_skipped: bool = Field(default=False, description="The user chose not to say how many guests")
    invitation_type: Literal["DIGITAL", "PRINT", "BOTH"] | None = Field(default=None, description="Digital invitations, printed cards, or both")
    rsvp: bool | None = Field(default=None, description="Whether guests are asked to accept or decline")
    rsvp_last_date: str | None = Field(default=None, description="Last date guests may respond")
    food: bool | None = Field(default=None, description="Whether guests are asked for a food preference")
    food_options: list[str] = Field(default_factory=list, description="The food choices guests pick from")
    session_choice: Literal["SINGLE", "MULTIPLE"] | None = Field(default=None, description="One session for the whole event, or several")
    session_count: int | None = Field(default=None, gt=0, le=100, description="How many sessions the user asked for")
    sessions: list[SessionRequirement] = Field(default_factory=list, description="Sessions the user named")
    # session names asked for as a suggestion, waiting for the user's yes or no (their times are worked out by rule)
    sessions_suggestion: Literal["ASKED", "FAILED", "DECLINED"] | None = None
    suggested_session_names: list[str] = Field(default_factory=list)
    # the user kept a session list whose first (entry) session is not the earliest
    session_order_confirmed: bool = False
    description: str | None = Field(default=None, description="General event description or theme")
    description_choice: Literal["TEXT", "NONE", "SUGGEST"] | None = Field(default=None, description="Own text, none, or a suggestion asked for")
    description_suggestion: str | None = Field(default=None, description="The suggestion waiting for the user's yes or no")
    ticket_price_mentioned: bool = Field(default=False, description="The user talked about ticket prices (which cannot be set)")
    organizer_name: str | None = Field(default=None, description="Administrators only: the organizer the event is for")
    # platform ids: filled in by matching against the platform, never read from the user or the model
    category_id: str | None = None
    subcategory_id: str | None = None
    organizer_id: str | None = None
    # the card design: what the user picked, and the platform's card it was matched to (asked only when there are several)
    card_choice: str | None = None
    card_id: str | None = None
    card_name: str | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_aliases_and_types(cls, data: Any) -> Any:
        """Map common alias field names and normalize types before validation."""
        if not isinstance(data, dict):
            return data

        normalized = dict(data)

        # Alias: name -> title
        if "name" in normalized and not normalized.get("title"):
            normalized["title"] = normalized.pop("name")

        # Alias: type / event_type -> category
        if "type" in normalized and not normalized.get("category"):
            normalized["category"] = normalized.pop("type")
        elif "event_type" in normalized and not normalized.get("category"):
            normalized["category"] = normalized.pop("event_type")

        # Alias: city / venue -> location
        if "city" in normalized and not normalized.get("location"):
            normalized["location"] = normalized.pop("city")
        elif "venue" in normalized and not normalized.get("location"):
            normalized["location"] = normalized.pop("venue")

        # Alias: capacity / guests -> expected_guests
        for alias in ("capacity", "guests"):
            if alias in normalized:
                value = normalized.pop(alias)
                normalized.setdefault("expected_guests", value)
        # Normalize a guest count passed as a string like "500 people" or "100"
        guests = normalized.get("expected_guests")
        if isinstance(guests, str):
            match = re.search(r"\d+", guests.replace(",", ""))
            normalized["expected_guests"] = int(match.group()) if match else None
        if isinstance(normalized.get("contact_number"), int):
            normalized["contact_number"] = str(normalized["contact_number"])
        if normalized.get("food_options") is None:
            normalized.pop("food_options", None)

        return normalized

    @field_validator(*_TEXT_FIELDS, mode="before")
    @classmethod
    def strip_whitespace(cls, val: Any) -> Any:
        if isinstance(val, str):
            val = val.strip()
            return val if val else None
        return val

    @property
    def name(self) -> str | None:
        """Alias for title."""
        return self.title

    @property
    def city(self) -> str | None:
        """Alias for location."""
        return self.location

    @property
    def event_type(self) -> str | None:
        """Alias for category."""
        return self.category

    def merge_with(self, other: "EventRequirements") -> "EventRequirements":
        """Accumulate new requirements onto existing requirements.

        A value in `other` replaces the earlier one; what `other` does not say stays. Sessions are combined by name.
        """
        combined = self.model_dump()
        incoming = other.model_dump(exclude_unset=True)

        for key in _MERGED:
            inc_val = incoming.get(key)
            if inc_val is not None:
                combined[key] = inc_val
        if other.end_time:
            combined["ends_next_day"] = other.ends_next_day
        if other.food_options:
            combined["food_options"] = other.food_options

        # Merge sessions by session name
        existing_sessions = {s["name"].lower(): s for s in combined.get("sessions", [])}
        for s in other.sessions:
            known = existing_sessions.get(s.name.lower(), {})
            existing_sessions[s.name.lower()] = {**known, **{k: v for k, v in s.model_dump().items() if v is not None}}
        combined["sessions"] = list(existing_sessions.values())
        if other.sessions:  # a changed list has its order looked at again
            combined["session_order_confirmed"] = False

        for flag in ("ticket_price_mentioned", "expected_guests_skipped"):
            combined[flag] = getattr(self, flag) or getattr(other, flag)
        # a newly named organizer has to be found again
        if other.organizer_name and other.organizer_name != self.organizer_name and not other.organizer_id:
            combined["organizer_id"] = None

        return EventRequirements.model_validate(combined)

    def get_missing_fields(self, rsvp_offered: bool = True, food_offered: bool = True) -> list[str]:
        """Every detail still waiting for the user's answer, in the order it is asked.

        RSVP and food preference are asked only when the administrator offers them and the invitations are not print-only.
        The organizer and subcategory depend on the platform's lists and are added by the platform match.
        """
        missing = [name for name in _ALWAYS_ASKED if not getattr(self, name)]
        if self.invitation_type and self.invitation_type != "PRINT":
            if rsvp_offered:
                if self.rsvp is None:
                    missing.append("rsvp")
                elif self.rsvp and not self.rsvp_last_date:
                    missing.append("rsvp_last_date")
            if food_offered:
                if self.food is None:
                    missing.append("food")
                elif self.food and not self.food_options:
                    missing.append("food_options")
        if self.session_choice is None:
            missing.append("session_choice")
        elif self.session_choice == "MULTIPLE" and (
            not self.sessions
            or any(not (s.start_time and s.end_time) for s in self.sessions)
            or (self.session_count and self.session_count != len(self.sessions))
        ):
            offered = self.sessions_suggestion == "ASKED" and not self.sessions and len(self.suggested_session_names) == self.session_count
            missing.append("sessions_confirm" if offered else "sessions")
        if self.expected_guests is None and not self.expected_guests_skipped:
            missing.append("expected_guests")
        if self.description_choice is None or (self.description_choice == "TEXT" and not self.description):
            missing.append("description")
        elif self.description_choice == "SUGGEST":
            missing.append("description_confirm" if self.description_suggestion else "description")
        return sorted(missing, key=QUESTION_ORDER.index)

    def is_complete(self) -> bool:
        """Check whether every detail has been answered."""
        return len(self.get_missing_fields()) == 0


def get_missing_fields(
    requirements: EventRequirements | dict[str, Any] | None, rsvp_offered: bool = True, food_offered: bool = True
) -> list[str]:
    """Helper to evaluate missing details from a model or dictionary (an unreadable dictionary counts as empty)."""
    if not isinstance(requirements, EventRequirements):
        try:
            requirements = EventRequirements.model_validate(requirements or {})
        except ValidationError as exc:
            bad = {str(error["loc"][0]) for error in exc.errors() if error["loc"]}
            requirements = EventRequirements.model_validate({k: v for k, v in (requirements or {}).items() if k not in bad})
    return requirements.get_missing_fields(rsvp_offered, food_offered)
