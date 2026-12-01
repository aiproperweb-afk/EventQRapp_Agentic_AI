"""Typed results of the write tools and of reading back what they created. Only the fields the agent uses are kept."""

from typing import Any, Literal

from pydantic import AwareDatetime, Field, field_validator

from app.schemas.tools import ToolModel

ID_PATTERN = r"^[0-9a-fA-F]{24}$"
# "created": by this request (or its earlier attempt with the same key); "already_recorded": made before, nothing was sent;
# "found": the event already had it
Outcome = Literal["created", "already_recorded", "found"]


class EventWritten(ToolModel):
    event_id: str = Field(pattern=ID_PATTERN)
    outcome: Outcome


class SessionWritten(ToolModel):
    event_id: str = Field(pattern=ID_PATTERN)
    session_id: str = Field(pattern=ID_PATTERN)
    # its place in the plan
    index: int = Field(ge=0)
    outcome: Outcome


class Period(ToolModel):
    start: AwareDatetime
    end: AwareDatetime


class SessionRecord(ToolModel):
    """A session as the platform holds it."""

    session_id: str = Field(alias="_id", pattern=ID_PATTERN)
    name: str
    schedule: Period


def _id_of(value: Any) -> Any:
    """A reference the backend may give filled in ({"_id": ..., "name": ...}) is kept as its id: its other details are not needed."""
    return value.get("_id") if isinstance(value, dict) else value


class StoredRsvp(ToolModel):
    enabled: bool = False
    closes_at: AwareDatetime | None = Field(default=None, alias="acceptanceLastDate")


class StoredFood(ToolModel):
    enabled: bool = False
    options: tuple[str, ...] = ()

    @field_validator("options", mode="before")
    @classmethod
    def plain_choices(cls, value: Any) -> Any:
        """Choices are stored as words, or as titled groups of words when someone set several questions in the app."""
        if not isinstance(value, list):
            return value
        return [choice for entry in value for choice in (entry.get("options", []) if isinstance(entry, dict) else [entry])]


class EventRecord(ToolModel):
    """An event as the platform holds it, for comparing with the approved plan."""

    event_id: str = Field(alias="_id", pattern=ID_PATTERN)
    title: str
    status: str
    description: str = ""
    category_id: str | None = Field(default=None, alias="categoryId")
    subcategory_id: str | None = Field(default=None, alias="subcategoryId")
    organizer_id: str | None = Field(default=None, alias="organizerId")
    location: str = ""
    host_name: str = Field(default="", alias="hostName")
    contact_number: str = Field(default="", alias="contactNumber")
    schedule: Period
    invitation_type: str = Field(default="", alias="invitationType")
    rsvp: StoredRsvp = StoredRsvp()
    food_preference: StoredFood = Field(default=StoredFood(), alias="dietaryPreference")

    @field_validator("category_id", "subcategory_id", "organizer_id", mode="before")
    @classmethod
    def references(cls, value: Any) -> Any:
        return _id_of(value)

    @field_validator("location", mode="before")
    @classmethod
    def venue(cls, value: Any) -> Any:
        return value.get("address", "") if isinstance(value, dict) else value or ""
