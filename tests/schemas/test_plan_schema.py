"""The EventPlan's own rules."""

import pytest
from pydantic import ValidationError

from app.schemas.plan import (
    BillingEstimate,
    CategoryPlan,
    EventPlan,
    RsvpPlan,
    SchedulePlan,
)

SOURCES = {f: "user_confirmed" for f in (
    "title", "category", "location", "date", "start_time", "end_time", "time_zone", "host_name", "contact_number", "invitation_type", "rsvp",
    "food_preference", "sessions",
)}
START, END = "2031-03-02T10:00:00+05:30", "2031-03-02T17:00:00+05:30"
SESSION = {"title": "Entry Session", "start": START, "end": END}
VALID = {
    "title": "Soil Day", "category": {"name": "Workshop"}, "location": {"name": "Pune"}, "provenance": SOURCES,
    "host": {"name": "Soil Trust", "contact_number": "9876543210"},
    "schedule": {"start": START, "end": END, "time_zone": "Asia/Kolkata"},
    "invitation_type": "DIGITAL", "rsvp": {"enabled": True, "last_date": "2031-03-01"}, "sessions": [SESSION],
    "food_preference": {"enabled": False, "options": []},
    "billing": {"rate_per_invitee": "3", "gst_percent": "18", "rate_source": "platform_rate", "gst_source": "backend"},
}


def test_a_minimal_plan_is_valid() -> None:
    assert EventPlan.model_validate(VALID).version == 3


@pytest.mark.parametrize("change", [
    {"title": "ab"}, {"title": "x" * 51}, {"location": {"name": "x" * 51}}, {"description": "x" * 181},
    {"description": "Fine text without a source"}, {"provenance": {}}, {"unknown": 1}, {"capacity": 40}, {"ticket_tiers": []},
    {"host": {"name": "Soil Trust", "contact_number": "12345"}}, {"sessions": []},
    {"sessions": [SESSION, {**SESSION, "title": "entry session"}]},
    {"sessions": [{**SESSION, "end": "2031-03-02T18:00:00+05:30"}]},
    {"invitation_type": "PRINT"}, {"rsvp": {"enabled": True, "last_date": "2031-03-03"}},
    {"food_preference": {"enabled": True, "options": []}}, {"food_preference": {"enabled": False, "options": ["Veg"]}},
    # nothing in a plan is marked as the agent's own suggestion
    {"provenance": {**SOURCES, "start_time": "suggested"}},
])
def test_invalid_plans_are_rejected(change: dict) -> None:
    with pytest.raises(ValidationError):
        EventPlan.model_validate({**VALID, **change})


@pytest.mark.parametrize("schedule", [
    {**VALID["schedule"], "end": START},
    {**VALID["schedule"], "start": "2031-03-02T10:00:00"},
    {**VALID["schedule"], "time_zone": "Mars/Olympus"},
])
def test_the_schedule_needs_zoned_ordered_times(schedule: dict) -> None:
    with pytest.raises(ValidationError):
        SchedulePlan.model_validate(schedule)


def test_a_category_cannot_claim_to_be_resolved_without_an_id() -> None:
    with pytest.raises(ValidationError):
        CategoryPlan(name="Workshop", status="resolved")


@pytest.mark.parametrize("rsvp", [{"enabled": True}, {"enabled": False, "last_date": "2031-03-01"}])
def test_only_rsvp_has_a_last_date(rsvp: dict) -> None:
    with pytest.raises(ValidationError):
        RsvpPlan.model_validate(rsvp)


@pytest.mark.parametrize("change", [{"expected_guests": 10}, {"total": "35.40"}, {"currency": "USD"}, {"rate_per_invitee": "-1"}])
def test_a_billing_estimate_is_complete_and_in_rupees(change: dict) -> None:
    with pytest.raises(ValidationError):
        BillingEstimate.model_validate({**VALID["billing"], **change})
