"""Phase 5: complete requirements become one typed EventPlan that follows the platform's rules."""

from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.graph.planning.graph import build_planning_graph
from app.schemas.plan import EventPlan, PlanSuggestions, Source
from app.services.billing_rates import BillingRates, price_for

COMPLETE = {
    "title": "PyCon India", "category": "Conference", "date": "15 December 2031", "location": "Hyderabad",
    "host_name": "Python India", "contact_number": "9876543210",
}


def plan_for(requirements: dict) -> dict:
    return build_planning_graph().invoke({"requirements": requirements})


def made(requirements: dict) -> EventPlan:
    return EventPlan.model_validate(plan_for(requirements)["event_plan"])


def suggest(model: MagicMock, *descriptions: str) -> None:
    model.with_structured_output.return_value.invoke.side_effect = [PlanSuggestions(description=d) for d in descriptions]


def test_a_valid_plan_separates_user_facts_from_suggestions(offline_model: MagicMock) -> None:
    suggest(offline_model, "A gathering for the Python community in Hyderabad.")

    result = plan_for(COMPLETE)

    assert result["status"] == "plan_ready"
    plan = EventPlan.model_validate(result["event_plan"])
    assert plan.schedule.start.isoformat() == "2031-12-15T10:00:00+05:30"
    assert plan.schedule.end.isoformat() == "2031-12-15T17:00:00+05:30"
    assert {plan.provenance[f] for f in ("title", "category", "location", "date", "host_name", "contact_number")} == {Source.USER}
    assert {plan.provenance[f] for f in ("start_time", "end_time", "time_zone", "invitation_type", "rsvp", "description")} == {Source.SUGGESTED}
    assert plan.category.status == "unresolved" and plan.category.category_id is None
    assert plan.host.contact_number == "9876543210"


def test_the_platform_defaults_follow_add_event() -> None:
    plan = made(COMPLETE)

    assert plan.invitation_type == "DIGITAL"
    assert plan.rsvp.enabled and str(plan.rsvp.last_date) == "2031-12-14"
    assert [(s.title, s.start, s.end, s.source) for s in plan.sessions] == [("Entry Session", plan.schedule.start, plan.schedule.end, Source.SUGGESTED)]
    assert any("live as soon as it is created" in a for a in plan.assumptions)


def test_billing_is_the_administrators_price_per_invitation_plus_gst() -> None:
    plan = made({**COMPLETE, "expected_guests": 1200})
    without_count = made(COMPLETE)

    bill = plan.billing
    assert (bill.rate_per_invitee, bill.gst_percent, bill.rate_source, bill.gst_source) == (Decimal(3), Decimal(18), "assumed_default", "assumed_default")
    assert (bill.subtotal, bill.gst, bill.total) == (Decimal("3600.00"), Decimal("648.00"), Decimal("4248.00"))
    assert plan.provenance["expected_guests"] == Source.USER
    assert without_count.billing.total is None
    assert any("₹3 per invitation + 18% GST" in a and "set by the administrator, could not be read" in a for a in without_count.assumptions)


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
    assert any(a.startswith("Ticket prices cannot be set") for a in plan.assumptions)


def test_user_times_sessions_type_and_description_are_confirmed_facts(offline_model: MagicMock) -> None:
    plan = made({
        **COMPLETE, "time": "9am to 6pm", "description": "Our yearly community day.", "session_count": 3, "invitation_type": "BOTH",
        "rsvp": True, "sessions": [{"name": "Keynote", "start_time": "9am", "end_time": "10am"}, {"name": "Workshops", "start_time": "after lunch"}],
    })

    assert (plan.schedule.start.hour, plan.schedule.end.hour) == (9, 18)
    assert plan.provenance["start_time"] == plan.provenance["description"] == plan.provenance["invitation_type"] == Source.USER
    assert plan.description == "Our yearly community day."
    keynote, workshops = plan.sessions
    assert (keynote.start.hour, keynote.end.hour, keynote.time_source) == (9, 10, Source.USER)
    assert (workshops.start, workshops.end, workshops.time_source) == (plan.schedule.start, plan.schedule.end, Source.SUGGESTED)
    assert any("3 sessions were asked for and 2" in a for a in plan.assumptions)
    assert any("after lunch" in a for a in plan.assumptions)
    offline_model.with_structured_output.assert_not_called()  # nothing to suggest


@pytest.mark.parametrize("change", [{"invitation_type": "PRINT"}, {"rsvp": False}])
def test_print_only_or_no_rsvp_has_no_rsvp(change: dict) -> None:
    plan = made({**COMPLETE, **change})

    assert (plan.rsvp.enabled, plan.rsvp.last_date) == (False, None)


def test_date_ranges_overnight_times_and_missing_year() -> None:
    ranged = plan_for({**COMPLETE, "date": "15-17 December 2031"})["event_plan"]["schedule"]
    night = plan_for({**COMPLETE, "time": "8pm to 1am"})["event_plan"]["schedule"]
    yearless = plan_for({**COMPLETE, "date": "3 March"})

    assert (ranged["start"][:10], ranged["end"][:10]) == ("2031-12-15", "2031-12-17")
    assert (night["start"][:10], night["end"][:10]) == ("2031-12-15", "2031-12-16")
    assert any("No year was given" in a for a in yearless["event_plan"]["assumptions"])


def test_a_suggestion_that_adds_facts_is_asked_again_then_left_out(offline_model: MagicMock) -> None:
    suggest(offline_model, "Join 500 developers, free lunch included.", "Win prizes at [venue name].")

    result = plan_for(COMPLETE)

    assert result["status"] == "plan_ready"
    assert result["event_plan"]["description"] is None
    assert "description" not in result["event_plan"]["provenance"]
    assert offline_model.with_structured_output.return_value.invoke.call_count == 2


def test_a_second_suggestion_can_repair_the_first(offline_model: MagicMock) -> None:
    suggest(offline_model, "x" * 400, "A conference for Python developers.")

    assert plan_for(COMPLETE)["event_plan"]["description"] == "A conference for Python developers."


def test_a_model_failure_still_gives_a_plan() -> None:
    result = plan_for(COMPLETE)

    assert result["status"] == "plan_ready"
    assert result["errors"] == ["Description suggestion error: ConnectionError"] * 2


def test_missing_requirements_give_a_structured_error() -> None:
    result = plan_for({"title": "PyCon India"})

    assert result["status"] == "planning_failed"
    assert result["planning_error"]["code"] == "MISSING_REQUIREMENTS"
    assert result["planning_error"]["fields"] == ["category", "date", "location", "host_name", "contact_number"]
    assert result["event_plan"] is None
    assert "draft_plan" not in result["node_trace"]


def test_unusable_values_are_refused_with_their_fields() -> None:
    result = plan_for({**COMPLETE, "title": "x" * 80, "date": "someday", "contact_number": "12345"})

    assert result["planning_error"]["code"] == "INVALID_REQUIREMENTS"
    assert set(result["planning_error"]["fields"]) == {"title", "date", "contact_number"}


@pytest.mark.parametrize(("sessions", "message"), [
    ([{"name": "Keynote"}, {"name": "keynote"}], "own name"),
    ([{"name": "Late", "start_time": "8pm", "end_time": "9pm"}], "within the event"),
])
def test_a_plan_that_breaks_the_platform_rules_is_not_passed_on(sessions: list, message: str) -> None:
    result = plan_for({**COMPLETE, "sessions": sessions})

    assert result["status"] == "planning_failed"
    assert result["planning_error"]["code"] == "INVALID_PLAN"
    assert any(message in d for d in result["planning_error"]["details"])
    assert result["event_plan"] is None
