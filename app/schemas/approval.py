"""The decision on a plan: what the user may answer, the change an edit asks for, and how an approval is shown."""

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.requirements import QUESTION_ORDER, EventRequirements

ApprovalStatus = Literal["pending", "approved", "rejected", "superseded"]
# platform ids are found by matching, never set by a change the user asks for
_SET_BY_MATCHING = frozenset({"category_id", "subcategory_id", "organizer_id", "card_id", "card_name"})


class Decision(StrEnum):
    APPROVE = "approve"
    EDIT = "edit"
    REJECT = "reject"


class PlanPatch(BaseModel):
    """A change the user asked for, as typed updates to the event's details. Nothing in it comes from a model."""

    model_config = ConfigDict(extra="forbid")

    # new values, by requirement field
    changes: dict[str, Any] = Field(default_factory=dict)
    # details to clear and ask again
    reopen: list[str] = Field(default_factory=list)
    # readings that have to be confirmed before they count, by detail
    candidates: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # parts of the request that could not be read
    not_understood: list[str] = Field(default_factory=list)

    @field_validator("changes")
    @classmethod
    def only_event_details(cls, changes: dict[str, Any]) -> dict[str, Any]:
        unknown = sorted(set(changes) - set(EventRequirements.model_fields))
        matched = sorted(name for name in changes if name in _SET_BY_MATCHING and changes[name] is not None)
        if unknown or matched:
            raise ValueError(f"Not details a change may set: {', '.join(unknown + matched)}.")
        EventRequirements.model_validate(changes)  # each value has the right type
        return changes

    @field_validator("reopen")
    @classmethod
    def known_details(cls, names: list[str]) -> list[str]:
        unknown = sorted(set(names) - set(QUESTION_ORDER))
        if unknown:
            raise ValueError(f"Unknown details: {', '.join(unknown)}.")
        return list(dict.fromkeys(names))

    @property
    def is_empty(self) -> bool:
        return not (self.changes or self.reopen or self.candidates)


class DecisionRequest(BaseModel):
    """A decision sent to the approvals route, for the exact plan version named in the address."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Decision
    change: str | None = Field(default=None, min_length=1, max_length=2000, description="For edit: what to change, in words")

    @model_validator(mode="after")
    def a_change_goes_with_edit(self) -> "DecisionRequest":
        if self.change and self.decision != Decision.EDIT:
            raise ValueError("A change is sent only with the decision 'edit'.")
        return self


class ApprovalView(BaseModel):
    approval_id: str
    thread_id: str
    revision: int
    status: ApprovalStatus
    plan: dict[str, Any]
