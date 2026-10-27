"""Event requirement and intent data schemas for Phase 4 Conversation Subgraph."""

from enum import Enum
import re
from typing import Any
from pydantic import BaseModel, Field, field_validator, model_validator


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


class TicketTierRequirement(BaseModel):
    """Specification for an event ticket tier."""

    name: str = Field(description="Tier name, e.g. Early Bird, General, VIP")
    price: float = Field(default=0.0, ge=0.0, description="Ticket price")
    currency: str = Field(default="INR", description="Currency code (e.g. INR, USD)")
    capacity: int | None = Field(
        default=None, gt=0, description="Maximum seats allocated for this tier"
    )


REQUIRED_EVENT_FIELDS = ("title", "category", "date", "location", "capacity")


class EventRequirements(BaseModel):
    """Structured event requirements extracted from conversation turns.

    Represents core requirements needed for event creation:
    - title / name
    - type / category
    - date
    - city / location
    - capacity
    - sessions
    - ticket tiers
    """

    title: str | None = Field(
        default=None, description="Title or name of the event"
    )
    category: str | None = Field(
        default=None,
        description="Event category or type, e.g. Conference, Workshop, Concert, Meetup",
    )
    date: str | None = Field(
        default=None, description="Date, dates, or schedule of the event"
    )
    location: str | None = Field(
        default=None, description="City, venue, or geographic location"
    )
    capacity: int | None = Field(
        default=None,
        gt=0,
        description="Total attendee capacity or expected audience size",
    )
    sessions: list[SessionRequirement] = Field(
        default_factory=list, description="List of sessions planned for the event"
    )
    ticket_tiers: list[TicketTierRequirement] = Field(
        default_factory=list, description="List of ticket tiers planned for the event"
    )
    description: str | None = Field(
        default=None, description="General event description or theme"
    )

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

        # Normalize capacity if passed as a string like "500 people" or "100"
        cap = normalized.get("capacity")
        if isinstance(cap, str):
            match = re.search(r"\d+", cap)
            if match:
                normalized["capacity"] = int(match.group())
            else:
                normalized["capacity"] = None

        return normalized

    @field_validator("title", "category", "date", "location", mode="before")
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
        Lists of sessions and ticket tiers are combined without duplicate names.
        """
        combined = self.model_dump()
        incoming = other.model_dump(exclude_unset=True)

        for key in ("title", "category", "date", "location", "capacity", "description"):
            inc_val = incoming.get(key)
            if inc_val is not None:
                combined[key] = inc_val

        # Merge sessions by session name
        existing_sessions = {s["name"].lower(): s for s in combined.get("sessions", [])}
        for s in other.sessions:
            existing_sessions[s.name.lower()] = s.model_dump()
        combined["sessions"] = list(existing_sessions.values())

        # Merge ticket tiers by tier name
        existing_tiers = {t["name"].lower(): t for t in combined.get("ticket_tiers", [])}
        for t in other.ticket_tiers:
            existing_tiers[t.name.lower()] = t.model_dump()
        combined["ticket_tiers"] = list(existing_tiers.values())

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
    except Exception:
        # If parsing dictionary fails, identify whichever keys are missing
        missing: list[str] = []
        for field in REQUIRED_EVENT_FIELDS:
            val = requirements.get(field)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(field)
        return missing
