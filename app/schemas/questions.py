"""A question the assistant asks: shown as options to pick or a box to type in, and answered by its id."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(description="What to send back when this option is chosen")
    label: str = Field(description="What to show")


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="The detail being asked; answers are sent under this id")
    header: str = Field(max_length=20)
    text: str
    type: Literal["choice", "text", "date", "time", "number", "phone"]
    options: list[Option] = Field(default_factory=list)
    allow_custom: bool = Field(default=True, description="Whether something other than an option may be typed")
    required: bool = True
