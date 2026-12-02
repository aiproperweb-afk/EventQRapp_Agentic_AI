"""A model's inventions must not become requirements."""

from unittest.mock import MagicMock

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.graph.conversation.graph import build_conversation_graph
from app.graph.conversation.grounding import ground, read_by_rules
from app.graph.conversation.nodes import (
    _classify_intent_heuristic,
    extract_requirements,
)
from app.schemas.requirements import EventRequirements, IntentCategory

# what gemma2:2b actually returned for the two words "create event"
INVENTED = {
    "title": "Python for Beginners Workshop", "category": "Workshop", "date": "2024-03-15",
    "location": "San Francisco, California", "capacity": 50, "host_name": "Jane Doe", "contact_number": "5551234567",
    "sessions": [{"name": "Introduction to Python", "start_time": "10:00 AM", "end_time": "12:00 PM"}],
    "ticket_tiers": [{"name": "Early Bird", "price": 50.0, "currency": "USD", "capacity": 30}],
    "description": "This workshop is designed for beginners.",
}


def answering_with(model: MagicMock, payload: dict) -> None:
    model.with_structured_output.return_value.invoke.side_effect = None
    model.with_structured_output.return_value.invoke.return_value = EventRequirements.model_validate(payload)


def replying(text: str, asked: list[str]) -> dict:
    """The state of a typed reply while the questions in `asked` are open."""
    return {"user_request": text, "missing_fields": asked, "pending_questions": [{"id": name} for name in asked], "requirements": {}}


def test_everything_invented_is_dropped(offline_model: MagicMock) -> None:
    answering_with(offline_model, INVENTED)

    result = extract_requirements({"user_request": "create event"})

    assert {k: v for k, v in result["requirements"].items() if v} == {}


def test_an_inventing_model_still_has_the_user_asked(offline_model: MagicMock) -> None:
    answering_with(offline_model, INVENTED)
    graph = build_conversation_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "invented"}}

    # (the offline intent model is replaced too, so intent falls back to the rules)
    result = graph.invoke({"user_id": "u", "user_request": "create event"}, config=config)

    asked = result["__interrupt__"][0].value
    assert asked["missing_fields"][:8] == ["title", "category", "date", "start_time", "end_time", "location", "host_name", "contact_number"]
    assert asked["collected"] == {}
    # what the model made up is at most offered for confirmation, and only if the user's words contain it
    assert all(not question["options"] for question in asked["questions"] if question["id"] in ("title", "date"))


def test_supported_values_are_kept_and_additions_trimmed() -> None:
    text = "Create a conference called DevDay in Delhi with 3 sessions for 120 people on 5 May 2031, hosted by Dev Club, contact 98765 43210"
    kept = ground(EventRequirements.model_validate({
        "title": "DevDay", "category": "Conference", "date": "2023-10-27", "location": "Delhi, India", "expected_guests": 100,
        "host_name": "Dev Club", "contact_number": "5551234567", "sessions": [{"name": "Front-End Development"}],
    }), text)

    assert (kept.title, kept.category, kept.location, kept.host_name) == ("DevDay", "Conference", "Delhi", "Dev Club")
    assert kept.date is None  # dates are read from the user's words by rule, never from the model
    assert kept.expected_guests is None  # 100 was never written
    assert kept.contact_number is None  # nor was that number
    assert kept.sessions == []
    said = read_by_rules(text)
    assert (said.date, said.session_count, said.session_choice) == ("5 May 2031", 3, "MULTIPLE")


def test_a_session_count_duration_or_phone_number_is_not_a_guest_count() -> None:
    assert read_by_rules("Plan a summit with 3 sessions").expected_guests is None
    assert read_by_rules("Plan a summit for 2 days").expected_guests is None
    assert read_by_rules("a summit, call 9876543210").expected_guests is None
    assert read_by_rules("a summit for 1,200 attendees").expected_guests == 1200
    assert read_by_rules("invite 250 guests").expected_guests == 250


@pytest.mark.parametrize(("text", "number"), [
    ("contact 9876543210", "9876543210"), ("call +91 98765 43210", "9876543210"), ("phone: 098765-43210", "9876543210"),
    ("my number is 9876543210", "9876543210"), ("contact number 12345", "12345"),
    ("on 2031-12-15 for 1200 people", None), ("order 123456 of 2031", None),
])
def test_contact_numbers(text: str, number: str | None) -> None:
    assert read_by_rules(text).contact_number == number


@pytest.mark.parametrize(("text", "kind", "rsvp"), [
    ("a meetup, print only", "PRINT", None), ("printed cards please", "PRINT", None), ("print and digital", "BOTH", None),
    ("digital invitations, no RSVP", "DIGITAL", False), ("with RSVP", None, True), ("a meetup", None, None),
])
def test_invitation_type_and_rsvp(text: str, kind: str | None, rsvp: bool | None) -> None:
    found = read_by_rules(text)

    assert (found.invitation_type, found.rsvp) == (kind, rsvp)


@pytest.mark.parametrize("text", ["VIP ticket 500 rupees", "tickets cost 200", "entry fee Rs 100", "free tickets", "ticket price of ₹50"])
def test_talk_of_ticket_prices_is_noticed(text: str) -> None:
    assert read_by_rules(text).ticket_price_mentioned


def test_ordinary_requests_do_not_count_as_price_talk() -> None:
    assert not read_by_rules("A meetup for 80 people at 5pm, contact 9876543210").ticket_price_mentioned


@pytest.mark.parametrize(("asked", "reply", "field", "value"), [
    (["contact_number"], "98765 43210", "contact_number", "9876543210"),
    (["contact_number"], "+91 98765-43210", "contact_number", "9876543210"),
    (["host_name"], "Priya Sharma", "host_name", "Priya Sharma"),
    (["location"], "Salt Lake Stadium", "location", "Salt Lake Stadium"),
    (["title"], "Annual Soil Day", "title", "Annual Soil Day"),
    (["date"], "15 December 2031", "date", "15 December 2031"),
])
def test_a_bare_reply_answers_the_question(asked: list[str], reply: str, field: str, value: object) -> None:
    result = extract_requirements(replying(reply, asked))

    assert result["requirements"][field] == value


@pytest.mark.parametrize("reply", ["no", "not sure", "still no details", "I don't know"])
def test_a_non_answer_fills_nothing(reply: str) -> None:
    result = extract_requirements(replying(reply, ["title"]))

    assert result["requirements"]["title"] is None


HOW = "from 10am to 5pm, digital invitations, no RSVP, no food preference, one session, no description, 40 guests"


def test_an_unusable_date_is_asked_again_with_the_reason() -> None:
    graph = build_conversation_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "past-date"}}

    first = graph.invoke({"user_id": "u", "user_request": f"Create a Meetup called Old Times in Pune on 2020-01-01, hosted by Old Club, contact 9876543210, {HOW}"}, config=config)
    asked = first["__interrupt__"][0].value
    second = graph.invoke(Command(resume="1 January 2031"), config=config)

    assert asked["missing_fields"] == ["date"]
    assert "already passed" in asked["question"]
    assert second["status"] == "ready_for_planning"


@pytest.mark.parametrize(("text", "intent"), [
    ("Create a conference called DevDay in Delhi with 3 sessions", IntentCategory.CREATE_EVENT),
    ("Tech conference in Kolkata, 20 November, 300 people, 3 sessions", IntentCategory.CREATE_EVENT),
    ("Plan the sessions for my conference", IntentCategory.MANAGE_SESSIONS),
    ("How do I create an event?", IntentCategory.GENERAL_QUERY),
    ("Please cancel my meetup", IntentCategory.UPDATE_EVENT),
    ("Hello there", IntentCategory.GENERAL_QUERY),
])
def test_rule_based_intent(text: str, intent: IntentCategory) -> None:
    assert _classify_intent_heuristic(text) == intent


def test_one_reply_can_give_the_host_and_the_number() -> None:
    result = extract_requirements(replying("Priya Sharma, 98765 43210", ["host_name", "contact_number"]))

    assert (result["requirements"]["host_name"], result["requirements"]["contact_number"]) == ("Priya Sharma", "9876543210")


def test_a_wrong_number_is_asked_again_with_the_reason() -> None:
    graph = build_conversation_graph(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "short-number"}}

    first = graph.invoke({"user_id": "u", "user_request": f"Create a Meetup called Soil Talk in Pune on 2031-01-01, hosted by Soil Trust, contact 12345, {HOW}"}, config=config)
    asked = first["__interrupt__"][0].value
    second = graph.invoke(Command(resume="9876543210"), config=config)

    assert asked["missing_fields"] == ["contact_number"]
    assert "10 digits" in asked["question"]
    assert second["status"] == "ready_for_planning"


def test_the_organizer_account_is_not_taken_as_the_host() -> None:
    text = "Create a Meetup called JS Night in Pune, for organizer Asha, hosted by JS Pune, contact 9876543210"

    kept = ground(EventRequirements.model_validate({"host_name": "Asha", "title": "Asha"}), text)

    assert (kept.host_name, kept.title) == ("JS Pune", None)
    assert ground(EventRequirements(host_name="Asha"), "A meetup for organizer Asha").host_name is None


@pytest.mark.parametrize(("text", "host"), [
    ("Plan a Birthday Party named Mira's 10th Birthday on 20 May 2031. Host Mira Das, contact 9831098310.", "Mira Das"),
    ("Create a meetup in Pune; Host Rahul Mehta, phone 9830012345", "Rahul Mehta"),
    ("Hosted by Soil Trust, contact 9876543210", "Soil Trust"),
    ("Host a wedding in Pune on 5 May", None),
    ("Host Conference called Soil Summit in Pune", None),
])
def test_a_host_written_as_a_label_is_read(text: str, host: str | None) -> None:
    from app.graph.conversation.grounding import _host_in

    assert _host_in(text) == host


@pytest.mark.parametrize(("text", "place"), [
    ("Create a wedding at Hotel Taj, Kolkata on 14 February 2031", "Hotel Taj, Kolkata"),
    ("an Exhibition called Handloom Expo at Science City, Kolkata on 2031-01-17", "Science City, Kolkata"),
    ("Create a meetup in Pune, Hosted by Soil Trust, contact 9876543210", "Pune"),
    ("Create a meetup in Pune, Digital invitations, no RSVP", "Pune"),
    ("a meetup at Salt Lake Stadium on 20 May", "Salt Lake Stadium"),
    ("a conference in Goa, from 10am to 5pm", "Goa"),
])
def test_a_place_with_a_town_after_a_comma_is_kept_whole(text: str, place: str) -> None:
    from app.graph.conversation.grounding import location_in

    assert location_in(text) == place
