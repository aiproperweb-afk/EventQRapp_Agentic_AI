"""Unit tests for EventRequirements schema and validators."""

import pytest

from app.schemas.requirements import (
    EventRequirements,
    IntentCategory,
    IntentOutput,
    SessionRequirement,
    get_missing_fields,
)


def test_event_requirements_aliases_and_normalization() -> None:
    req = EventRequirements.model_validate({
        "name": "Cloud Native Summit",
        "city": "Bengaluru",
        "type": "Conference",
        "capacity": "500 attendees",
        "host_name": "Cloud India",
        "contact_number": "9876543210",
        "date": "2026-11-20",
        "time": "whenever",
    })

    assert req.title == "Cloud Native Summit"
    assert req.name == "Cloud Native Summit"
    assert req.location == "Bengaluru"
    assert req.city == "Bengaluru"
    assert req.category == "Conference"
    assert req.event_type == "Conference"
    assert req.expected_guests == 500
    assert req.date == "2026-11-20"
    assert req.start_time is None  # no time is ever filled in
    assert req.get_missing_fields() == ["start_time", "end_time", "invitation_type", "session_choice", "description"]


def test_missing_fields_detection() -> None:
    req = EventRequirements(title="Hackathon", location="Mumbai")
    missing = req.get_missing_fields()

    assert "category" in missing
    assert "date" in missing
    assert "host_name" in missing and "contact_number" in missing
    assert "title" not in missing
    assert "location" not in missing
    assert req.is_complete() is False


def test_requirement_multi_turn_merge() -> None:
    turn1 = EventRequirements(title="Fintech Meetup", location="Hyderabad")
    turn2 = EventRequirements(
        category="Meetup",
        date="2026-12-05",
        expected_guests=150,
        host_name="Fin Club",
        contact_number="9876543210",
        sessions=[SessionRequirement(name="Opening Keynote", start_time="10:00 AM")],
    )

    merged = turn1.merge_with(turn2)

    assert merged.title == "Fintech Meetup"
    assert merged.location == "Hyderabad"
    assert merged.category == "Meetup"
    assert merged.date == "2026-12-05"
    assert merged.expected_guests == 150
    assert len(merged.sessions) == 1
    assert merged.sessions[0].name == "Opening Keynote"
    assert merged.get_missing_fields() == ["start_time", "end_time", "invitation_type", "session_choice", "description"]
    done = merged.merge_with(EventRequirements(
        start_time="10:00", end_time="17:00", invitation_type="PRINT", session_choice="SINGLE", description_choice="NONE",
    ))
    assert done.is_complete()


def test_session_schema() -> None:
    session = SessionRequirement(name="AI Workshop", start_time="02:00 PM", end_time="04:00 PM", description="Hands-on agent building")

    assert session.name == "AI Workshop"


def test_there_are_no_ticket_prices_or_required_capacity() -> None:
    req = EventRequirements.model_validate({"ticket_tiers": [{"name": "VIP", "price": 999}]})

    assert "ticket_tiers" not in req.model_dump()
    assert "capacity" not in req.get_missing_fields()
    assert "expected_guests" not in EventRequirements(expected_guests_skipped=True).get_missing_fields()


def test_intent_output_schema() -> None:
    intent = IntentOutput(intent=IntentCategory.CREATE_EVENT, confidence=0.95)
    assert intent.intent == IntentCategory.CREATE_EVENT
    assert intent.confidence == 0.95


def test_get_missing_fields_helper_handles_dict_and_none() -> None:
    everything = get_missing_fields(None)
    assert everything == [
        "title", "category", "date", "start_time", "end_time", "location", "host_name", "contact_number", "invitation_type", "session_choice",
        "expected_guests", "description",
    ]
    assert get_missing_fields({"title": "Test", "invitation_type": "nonsense"}) == everything[1:]



DIGITAL = {"invitation_type": "DIGITAL"}


def test_rsvp_and_food_are_asked_only_when_they_apply() -> None:
    assert {"rsvp", "food"} <= set(get_missing_fields(DIGITAL))
    assert not {"rsvp", "food"} & set(get_missing_fields({"invitation_type": "PRINT"}))
    assert not {"rsvp", "food"} & set(get_missing_fields(DIGITAL, rsvp_offered=False, food_offered=False))
    assert {"rsvp_last_date", "food_options"} <= set(get_missing_fields({**DIGITAL, "rsvp": True, "food": True}))


@pytest.mark.parametrize(("change", "missing"), [
    ({"session_choice": "MULTIPLE"}, True),
    ({"session_choice": "MULTIPLE", "sessions": [{"name": "Talk", "start_time": "10:00"}]}, True),
    ({"session_choice": "MULTIPLE", "session_count": 2, "sessions": [{"name": "Talk", "start_time": "10:00", "end_time": "11:00"}]}, True),
    ({"session_choice": "MULTIPLE", "sessions": [{"name": "Talk", "start_time": "10:00", "end_time": "11:00"}]}, False),
    ({"session_choice": "SINGLE"}, False),
])
def test_sessions_are_asked_until_each_has_its_times(change: dict, missing: bool) -> None:
    assert ("sessions" in get_missing_fields(change)) is missing
