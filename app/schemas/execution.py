"""Typed results of the write tools and of reading back what they created, and how an execution of a plan stands.

Of the platform's replies only the fields the agent uses are kept.
"""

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


class StepFailure(ToolModel):
    """Why a step did not succeed."""

    code: str
    message: str
    retryable: bool = False
    # something may have been created all the same
    may_have_happened: bool = False
    # trying again cannot help
    final: bool = False


class ExecutionStep(ToolModel):
    """One thing to create, as the agent's write record has it.

    "pending": not asked for yet; "done": the platform confirmed it; "failed": it was not made; "unknown": it may have been.
    """

    kind: Literal["EVENT", "SESSION"]
    index: int | None = None
    label: str
    key: str
    status: Literal["pending", "done", "failed", "unknown"] = "pending"
    attempts: int = Field(default=0, ge=0)
    result_id: str | None = None


class Difference(ToolModel):
    """Where what the platform holds is not what was approved."""

    what: str
    approved: str
    found: str


class Execution(ToolModel):
    """The carrying out of one approved plan, as it is kept in graph state.

    "due": approved and not finished (running, or waiting for the user); "completed" and "completed_with_differences": everything
    was created and read back; "stopped": ended before that; "unavailable": there was no sign-in to create it with.
    """

    approval_id: str
    status: Literal["due", "completed", "completed_with_differences", "stopped", "unavailable"] = "due"
    # the turn whose reply (approve, or try again) allows writing: a step run for any other turn writes nothing and asks first
    turn: str | None = None
    # the node to run next
    step: Literal["create_event", "create_sessions", "verify", "ask", "stop", "end"] = "create_event"
    rounds: int = 0
    note: str = ""
    failure: StepFailure | None = None
    steps: tuple[ExecutionStep, ...] = ()
    # whether what is reported was read back from the platform
    checked: bool = False
    differences: tuple[Difference, ...] = ()
