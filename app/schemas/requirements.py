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
    start_time: str | None = Field(
        default=None, description="Start date/time of the session"
    )
    end_time: str | None = Field(
        default=None, description="End date/time of the session"
    )
    description: str | None = Field(
        default=None, description="Short summary of session contents"
    )


# what Add Event needs before an event can be created
REQUIRED_EVENT_FIELDS = ("title", "category", "date", "location", "host_name", "contact_number")
_TEXT_FIELDS = ("title", "category", "subcategory", "date", "time", "location", "host_name", "contact_number", "organizer_name", "description")


class EventRequirements(BaseModel):
    """Structured event requirements extracted from conversation turns.

    The details the LGPSM Add Event form uses. There is no ticket price and no capacity: invitations are billed per guest at a
    rate only the administrator sets.
    """

    title: str | None = Field(default=None, description="Title or name of the event")
    category: str | None = Field(default=None, description="Event category or type, e.g. Conference, Workshop, Concert, Meetup")
    subcategory: str | None = Field(default=None, description="The kind of event within the category")
    date: str | None = Field(default=None, description="Date, dates, or schedule of the event")
    time: str | None = Field(default=None, description="Start and end time of the event, as the user wrote it")
    location: str | None = Field(default=None, description="City, venue, or geographic location")
    host_name: str | None = Field(default=None, description="The host named on the invitations")
    contact_number: str | None = Field(default=None, description="The host's phone number for guests")
    expected_guests: int | None = Field(default=None, gt=0, description="How many guests are expected (used only to estimate the cost)")
    session_count: int | None = Field(default=None, gt=0, le=100, description="How many sessions the user asked for")
    sessions: list[SessionRequirement] = Field(default_factory=list, description="Sessions the user named")
    invitation_type: Literal["DIGITAL", "PRINT", "BOTH"] | None = Field(default=None, description="Digital invitations, printed cards, or both")
    rsvp: bool | None = Field(default=None, description="Whether guests are asked to accept or decline")
    description: str | None = Field(default=None, description="General event description or theme")
    ticket_price_mentioned: bool = Field(default=False, description="The user talked about ticket prices (which cannot be set)")
    organizer_name: str | None = Field(default=None, description="Administrators only: the organizer the event is for")
    # platform ids: filled in by matching against the platform, never read from the user or the model
    category_id: str | None = None
    subcategory_id: str | None = None
    organizer_id: str | None = None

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

        Non-null incoming fields overwrite existing null fields.
        Sessions are combined by name.
        """
        combined = self.model_dump()
        incoming = other.model_dump(exclude_unset=True)

        for key in (*_TEXT_FIELDS, "expected_guests", "session_count", "invitation_type", "rsvp", "category_id", "subcategory_id", "organizer_id"):
            inc_val = incoming.get(key)
            if inc_val is not None:
                combined[key] = inc_val

        # Merge sessions by session name
        existing_sessions = {s["name"].lower(): s for s in combined.get("sessions", [])}
        for s in other.sessions:
            known = existing_sessions.get(s.name.lower(), {})
            existing_sessions[s.name.lower()] = {**known, **{k: v for k, v in s.model_dump().items() if v is not None}}
        combined["sessions"] = list(existing_sessions.values())

        combined["ticket_price_mentioned"] = self.ticket_price_mentioned or other.ticket_price_mentioned
        # a newly named organizer has to be found again
        if other.organizer_name and other.organizer_name != self.organizer_name and not other.organizer_id:
            combined["organizer_id"] = None

        return EventRequirements.model_validate(combined)

    def get_missing_fields(self) -> list[str]:
        """Return the list of required fields that are currently missing."""
        missing: list[str] = []
        for field in REQUIRED_EVENT_FIELDS:
            val = getattr(self, field, None)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(field)
        return missing

    def is_complete(self) -> bool:
        """Check whether all required fields are present."""
        return len(self.get_missing_fields()) == 0


def get_missing_fields(requirements: EventRequirements | dict[str, Any] | None) -> list[str]:
    """Helper to evaluate missing required fields from a model or dictionary."""
    if requirements is None:
        return list(REQUIRED_EVENT_FIELDS)
    if isinstance(requirements, EventRequirements):
        return requirements.get_missing_fields()
    try:
        model = EventRequirements.model_validate(requirements)
        return model.get_missing_fields()
    except ValidationError:
        # If parsing dictionary fails, identify whichever keys are missing
        missing: list[str] = []
        for field in REQUIRED_EVENT_FIELDS:
            val = requirements.get(field)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(field)
        return missing
