"""Planning: the user's answers become one typed EventPlan that follows the platform's rules, with nothing filled in for them."""

from decimal import Decimal

import pytest

from app.graph.planning.graph import build_planning_graph
from app.graph.planning.nodes import MAX_CORRECTIONS, validate_plan
from app.schemas.plan import EventPlan, Source
from app.services.billing_rates import BillingRates, price_for

COMPLETE = {
    "title": "PyCon India", "category": "Conference", "date": "15 December 2031", "start_time": "10:00", "end_time": "17:00",
    "location": "Hyderabad", "host_name": "Python India", "contact_number": "9876543210", "invitation_type": "DIGITAL", "rsvp": False,
    "food": False, "session_choice": "SINGLE", "expected_guests_skipped": True, "description_choice": "NONE",
}


def plan_for(requirements: dict) -> dict:
    return build_planning_graph().invoke({"requirements": requirements})


def handed_back(result: dict) -> list[str]:
    """The details planning returned to the conversation; no plan was made from them."""
    assert result["status"] == "needs_correction", result
    assert result["event_plan"] is None and "draft_plan" not in result["node_trace"]
    return list(result["validation"]["problems"])


def made(requirements: dict) -> EventPlan:
    return EventPlan.model_validate(plan_for(requirements)["event_plan"])


def test_a_plan_holds_only_what_the_user_and_the_platform_said() -> None:
    result = plan_for(COMPLETE)

    assert result["status"] == "plan_ready"
    plan = EventPlan.model_validate(result["event_plan"])
    assert plan.schedule.start.isoformat() == "2031-12-15T10:00:00+05:30"
    assert plan.schedule.end.isoformat() == "2031-12-15T17:00:00+05:30"
    assert {name for name, source in plan.provenance.items() if source != Source.USER} == {"time_zone"}
    assert plan.provenance["time_zone"] == Source.PLATFORM
    assert plan.description is None and "description" not in plan.provenance
    assert plan.category.status == "unresolved" and plan.category.category_id is None
    assert not plan.rsvp.enabled and not plan.food_preference.enabled
    assert [(s.title, s.start, s.end) for s in plan.sessions] == [("Entry Session", plan.schedule.start, plan.schedule.end)]
    assert any("live as soon as it is created" in note for note in plan.notes)


@pytest.mark.parametrize("name", [
    "title", "category", "date", "start_time", "end_time", "location", "host_name", "contact_number", "invitation_type", "rsvp", "food",
    "session_choice", "description_choice",
])
def test_a_detail_without_an_answer_goes_back_to_be_asked(name: str) -> None:
    result = plan_for({key: value for key, value in COMPLETE.items() if key != name})

    assert len(handed_back(result)) == 1


def test_rsvp_food_and_sessions_are_the_users_answers() -> None:
    plan = made({
        **COMPLETE, "invitation_type": "BOTH", "rsvp": True, "rsvp_last_date": "10 December 2031", "food": True, "food_options": ["Veg", "Jain"],
        "description_choice": "TEXT", "description": "Our yearly community day.", "session_choice": "MULTIPLE", "session_count": 2,
        "sessions": [
            {"name": "Keynote", "start_time": "10:00", "end_time": "11:00"}, {"name": "Workshops", "start_time": "14:00", "end_time": "17:00"},
        ],
    })

    assert (plan.rsvp.enabled, str(plan.rsvp.last_date)) == (True, "2031-12-10")
    assert plan.food_preference.options == ["Veg", "Jain"]
    assert plan.description == "Our yearly community day."
    assert [(s.title, s.start.hour, s.end.hour) for s in plan.sessions] == [("Keynote", 10, 11), ("Workshops", 14, 17)]


def test_print_only_has_no_rsvp_or_food_question() -> None:
    plan = made({**COMPLETE, "invitation_type": "PRINT", "rsvp": True, "food": True, "food_options": ["Veg"]})

    assert not plan.rsvp.enabled and not plan.food_preference.enabled
    assert any("print-only event has no RSVP" in note for note in plan.notes)


def test_billing_is_the_administrators_price_per_invitation_plus_gst() -> None:
    plan = made({**COMPLETE, "expected_guests": 1200})
    without_count = made(COMPLETE)

    bill = plan.billing
    assert (bill.rate_per_invitee, bill.gst_percent, bill.rate_source, bill.gst_source) == (Decimal(3), Decimal(18), "assumed_default", "assumed_default")
    assert (bill.subtotal, bill.gst, bill.total) == (Decimal("3600.00"), Decimal("648.00"), Decimal("4248.00"))
    assert plan.provenance["expected_guests"] == Source.USER
    assert without_count.billing.total is None
    assert any("₹3 per guest + 18% GST" in note and "set by the administrator, could not be read" in note for note in without_count.notes)


@pytest.mark.parametrize(("guests", "rate", "gst", "expected"), [
    (1, "3", "18", ("3.00", "0.54", "3.54")), (7, "2.5", "18", ("17.50", "3.15", "20.65")), (3, "1.115", "0", ("3.35", "0.00", "3.35")),
])
def test_amounts_are_rounded_like_the_backend_bill(guests: int, rate: str, gst: str, expected: tuple) -> None:
    amounts = price_for(guests, BillingRates(Decimal(rate), Decimal(gst), "organizer_rate", "backend"))

    assert amounts == tuple(Decimal(v) for v in expected)


def test_nobody_can_set_a_ticket_price() -> None:
    plan = made({**COMPLETE, "ticket_price_mentioned": True, "ticket_tiers": [{"name": "VIP", "price": 500}], "expected_guests": 10})

    assert plan.billing.rate_per_invitee == Decimal(3)
    assert "ticket_tiers" not in plan.model_dump()
    assert any(note.startswith("Ticket prices cannot be set") for note in plan.notes)


def test_several_days_and_an_end_on_the_next_day() -> None:
    ranged = plan_for({**COMPLETE, "date": "15-17 December 2031"})["event_plan"]["schedule"]
    night = plan_for({**COMPLETE, "start_time": "20:00", "end_time": "01:00", "ends_next_day": True})["event_plan"]["schedule"]

    assert (ranged["start"][:10], ranged["end"][:10]) == ("2031-12-15", "2031-12-17")
    assert (night["start"][:10], night["end"][:10]) == ("2031-12-15", "2031-12-16")


@pytest.mark.parametrize(("change", "field"), [
    ({"title": "x" * 80}, "title"), ({"date": "someday"}, "date"), ({"date": "1 January 2020"}, "date"), ({"contact_number": "12345"}, "contact_number"),
    ({"start_time": "20:00", "end_time": "01:00"}, "end_time"),  # an end on the next day has to be said
    ({"rsvp": True, "rsvp_last_date": "20 December 2031"}, "rsvp_last_date"),
    ({"session_choice": "MULTIPLE", "sessions": [{"name": "Late", "start_time": "20:00", "end_time": "21:00"}]}, "sessions"),
    ({"date": "15-17 December 2031", "session_choice": "MULTIPLE", "sessions": [{"name": "Talk", "start_time": "10:00", "end_time": "11:00"}]}, "sessions"),
])
def test_unusable_values_go_back_with_their_fields(change: dict, field: str) -> None:
    result = plan_for({**COMPLETE, **change})

    assert handed_back(result) == [field]
    assert result["validation"]["problems"][field].endswith(".")


def test_planning_gives_up_after_handing_the_details_back_a_few_times() -> None:
    missing = build_planning_graph().invoke({"requirements": {**COMPLETE, "title": None}, "corrections": MAX_CORRECTIONS})
    unusable = build_planning_graph().invoke({"requirements": {**COMPLETE, "contact_number": "12"}, "corrections": MAX_CORRECTIONS})

    assert missing["status"] == unusable["status"] == "planning_failed"
    assert (missing["planning_error"]["code"], missing["planning_error"]["fields"]) == ("MISSING_REQUIREMENTS", ["title"])
    assert (unusable["planning_error"]["code"], unusable["planning_error"]["fields"]) == ("INVALID_REQUIREMENTS", ["contact_number"])


def test_data_that_is_not_requirements_at_all_fails() -> None:
    result = plan_for({**COMPLETE, "invitation_type": "PIGEON"})

    assert result["planning_error"]["code"] == "INVALID_REQUIREMENTS" and result["event_plan"] is None


def test_the_schema_is_a_last_check_on_the_draft() -> None:
    draft = plan_for(COMPLETE)["event_plan"]
    twice = [{**draft["sessions"][0]}, {**draft["sessions"][0]}]

    result = validate_plan({"event_plan": {**draft, "sessions": twice}})

    assert result["planning_error"]["code"] == "INVALID_PLAN"
    assert any("own name" in detail for detail in result["planning_error"]["details"])
    assert result["event_plan"] is None
