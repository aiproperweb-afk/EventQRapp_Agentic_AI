"""Unit tests for EventRequirements schema and validators."""

import pytest
from pydantic import ValidationError

from app.schemas.requirements import (
    EventRequirements,
    IntentCategory,
    IntentOutput,
    SessionRequirement,
    TicketTierRequirement,
    get_missing_fields,
)


def test_event_requirements_aliases_and_normalization() -> None:
    req = EventRequirements.model_validate({
        "name": "Cloud Native Summit",
        "city": "Bengaluru",
        "type": "Conference",
        "capacity": "500 attendees",
        "date": "2026-11-20",
    })

    assert req.title == "Cloud Native Summit"
    assert req.name == "Cloud Native Summit"
    assert req.location == "Bengaluru"
    assert req.city == "Bengaluru"
    assert req.category == "Conference"
    assert req.event_type == "Conference"
    assert req.capacity == 500
    assert req.date == "2026-11-20"
    assert req.is_complete() is True
    assert req.get_missing_fields() == []


def test_missing_fields_detection() -> None:
    req = EventRequirements(title="Hackathon", location="Mumbai")
    missing = req.get_missing_fields()

    assert "category" in missing
    assert "date" in missing
    assert "capacity" in missing
    assert "title" not in missing
    assert "location" not in missing
    assert req.is_complete() is False


def test_requirement_multi_turn_merge() -> None:
    turn1 = EventRequirements(title="Fintech Meetup", location="Hyderabad")
    turn2 = EventRequirements(
        category="Meetup",
        date="2026-12-05",
        capacity=150,
        sessions=[SessionRequirement(name="Opening Keynote", start_time="10:00 AM")],
        ticket_tiers=[TicketTierRequirement(name="General", price=0.0)],
    )

    merged = turn1.merge_with(turn2)

    assert merged.title == "Fintech Meetup"
    assert merged.location == "Hyderabad"
    assert merged.category == "Meetup"
    assert merged.date == "2026-12-05"
    assert merged.capacity == 150
    assert len(merged.sessions) == 1
    assert merged.sessions[0].name == "Opening Keynote"
    assert len(merged.ticket_tiers) == 1
    assert merged.ticket_tiers[0].name == "General"
    assert merged.is_complete() is True


def test_session_and_tier_schemas() -> None:
    session = SessionRequirement(
        name="AI Workshop",
        start_time="02:00 PM",
        end_time="04:00 PM",
        description="Hands-on agent building",
    )
    assert session.name == "AI Workshop"

    tier = TicketTierRequirement(name="VIP", price=999.0, currency="INR", capacity=50)
    assert tier.price == 999.0
    assert tier.capacity == 50


def test_intent_output_schema() -> None:
    intent = IntentOutput(intent=IntentCategory.CREATE_EVENT, confidence=0.95)
    assert intent.intent == IntentCategory.CREATE_EVENT
    assert intent.confidence == 0.95


def test_get_missing_fields_helper_handles_dict_and_none() -> None:
    assert len(get_missing_fields(None)) == 5
    assert get_missing_fields({"title": "Test"}) == ["category", "date", "location", "capacity"]

