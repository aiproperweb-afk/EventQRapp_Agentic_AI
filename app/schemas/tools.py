"""Typed results of the backend read tools. Only the fields the agent uses are kept."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", populate_by_name=True)


class CurrentUser(ToolModel):
    user_id: str = Field(alias="_id", min_length=1)
    full_name: str = Field(alias="fullName")
    role: Literal["ADMIN", "ORGANIZER", "SYSTEM_USER"]
    # the signed-in person's own details, offered to them as answers about the host
    phone: str = ""
    organization_name: str = ""


class Subcategory(ToolModel):
    id: str = Field(alias="_id")
    name: str
    active: bool = Field(default=True, alias="isActive")


class Category(ToolModel):
    id: str = Field(alias="_id")
    name: str
    subcategories: tuple[Subcategory, ...] = ()


class EventFeatures(ToolModel):
    """What the administrator has switched on. `known` is False when the platform could not be asked."""

    rsvp: bool = Field(default=True, alias="allowEventRSVP")
    food_preference: bool = Field(default=True, alias="askFoodPreference")
    known: bool = True


class Organizer(ToolModel):
    user_id: str = Field(alias="_id")
    full_name: str = Field(alias="fullName")
    email: str = ""
    organization_name: str = ""

    @property
    def label(self) -> str:
        return self.organization_name or self.full_name
