"""Phase 8: a change asked for in words becomes a typed patch, by rule. What cannot be read is reported, never guessed."""

from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError

from app.graph.review.edits import CLEARS, apply_patch, read_change
from app.schemas.approval import PlanPatch
from app.schemas.requirements import QUESTION_ORDER, EventRequirements

TODAY = date(2030, 6, 1)
CURRENT = {
    "title": "Soil Summit", "category": "Conference", "category_id": "c1", "date": "2031-03-02", "start_time": "10:00", "end_time": "17:00",
    "location": "Pune", "host_name": "Soil Trust", "contact_number": "9876543210", "invitation_type": "DIGITAL", "rsvp": True,
    "rsvp_last_date": "2031-03-01", "food": True, "food_options": ["Veg"], "session_choice": "SINGLE", "expected_guests": 80,
    "description_choice": "TEXT", "description": "A day about soil.",
}


def read(text: str, **current: Any) -> PlanPatch:
    return read_change(text, {**CURRENT, **current}, TODAY)


@pytest.mark.parametrize(("text", "changes"), [
    ("change the venue to Mumbai", {"location": "Mumbai"}),
    ("Change the location to navi mumbai.", {"location": "navi mumbai"}),
    ("venue: Salt Lake Stadium", {"location": "Salt Lake Stadium"}),
    ("please move the event to 5 March 2031", {"date": "5 March 2031"}),
    ("set the date to 2031-03-09", {"date": "2031-03-09"}),
    ("rename it to Soil Day", {"title": "Soil Day"}),
    ("call the event Green Meet", {"title": "Green Meet"}),
    ("update the title to Salt and Pepper Night", {"title": "Salt and Pepper Night"}),
    ("start at 11am", {"start_time": "11:00"}),
    ("it ends at 6pm", {"end_time": "18:00", "ends_next_day": False}),
    ("change the end time to 1am next day", {"end_time": "01:00", "ends_next_day": True}),
    ("change the time to 11am-3pm", {"start_time": "11:00", "end_time": "15:00", "ends_next_day": False}),
    ("change the host to Anand and Sons", {"host_name": "Anand and Sons"}),
    ("change the contact number to 98765 00000", {"contact_number": "9876500000"}),
    ("make it printed cards only", {"invitation_type": "PRINT"}),
    ("make the invitations both", {"invitation_type": "BOTH"}),
    ("change the invitation type to digital", {"invitation_type": "DIGITAL"}),
    ("no RSVP", {"rsvp": False, "rsvp_last_date": None}),
    ("turn off RSVP", {"rsvp": False, "rsvp_last_date": None}),
    ("change the RSVP date to 27 February 2031", {"rsvp_last_date": "27 February 2031"}),
    ("remove the food preference", {"food": False, "food_options": []}),
    ("change the food choices to Veg, Jain and Vegan", {"food": True, "food_options": ["Veg", "Jain", "Vegan"]}),
    ("remove the description", {"description_choice": "NONE", "description": None}),
    ("description: Soil, water and seeds", {"description_choice": "TEXT", "description": "Soil, water and seeds"}),
    ("change the number of guests to 120", {"expected_guests": 120, "expected_guests_skipped": None}),
    ("change the type to Charity", {"category": "Charity", "subcategory": None, "category_id": None, "subcategory_id": None}),
])
def test_a_named_detail_with_a_value_changes_it(text: str, changes: dict) -> None:
    patch = read(text)
    expected = {k: v for k, v in changes.items() if k != "expected_guests_skipped"}

    assert patch.changes == expected, patch
    assert not (patch.reopen or patch.candidates or patch.not_understood)


def test_several_changes_in_one_request() -> None:
    patch = read("change the venue to Mumbai and the start time to 11am, rename it to Soil Day; no RSVP")

    assert patch.changes == {"location": "Mumbai", "start_time": "11:00", "title": "Soil Day", "rsvp": False, "rsvp_last_date": None}
    assert not patch.not_understood


@pytest.mark.parametrize(("text", "details"), [
    ("change the venue", ["location"]), ("date", ["date"]), ("edit the start time", ["start_time"]),
    ("change the time", ["start_time", "end_time"]), ("choose another type", ["category"]), ("redo the sessions", ["session_choice"]),
    ("change the description again", ["description"]), ("rename it", ["title"]),
])
def test_a_detail_named_alone_is_asked_again(text: str, details: list[str]) -> None:
    patch = read(text)

    assert patch.reopen == details and patch.changes == {}


def test_a_value_that_could_mean_two_things_is_asked_with_the_readings() -> None:
    clock = read("start at 6:00")
    day = read("change the date to next Friday")

    assert clock.reopen == ["start_time"] and [o["value"] for o in clock.candidates["start_time"]["options"]] == ["06:00", "18:00"]
    assert day.reopen == ["date"] and day.candidates["date"]["options"]
    assert apply_patch(CURRENT, clock)["start_time"] is None


def test_a_new_session_list_replaces_the_old_one() -> None:
    patch = read("Sessions: Keynote 10am-11am; Field walk 2pm-4pm")
    together = read("change the venue to Mumbai and change the sessions to Keynote 10am-11am; Talk 11am-12pm")

    assert [s["name"] for s in patch.changes["sessions"]] == ["Keynote", "Field walk"]
    assert (patch.changes["session_choice"], patch.changes["session_count"]) == ("MULTIPLE", 2)
    assert together.changes["location"] == "Mumbai" and [s["name"] for s in together.changes["sessions"]] == ["Keynote", "Talk"]


@pytest.mark.parametrize("text", ["3 sessions", "change the sessions to 3", "I want 3 sessions"])
def test_a_number_of_sessions_clears_the_list_to_be_asked(text: str) -> None:
    patch = read(text, session_choice="MULTIPLE", sessions=[{"name": "A", "start_time": "10:00", "end_time": "11:00"}], session_count=1)

    assert (patch.changes["session_choice"], patch.changes["session_count"], patch.changes["sessions"]) == ("MULTIPLE", 3, [])


def test_one_session() -> None:
    assert read("one session", session_choice="MULTIPLE", session_count=3).changes["session_choice"] == "SINGLE"
    assert read("change the sessions to 1", session_choice="MULTIPLE").changes["session_choice"] == "SINGLE"


@pytest.mark.parametrize("text", [
    "make it better", "don't change the venue", "do not turn off RSVP", "hmm", "I like it a lot", "delete the keynote",
])
def test_what_cannot_be_read_changes_nothing(text: str) -> None:
    patch = read(text)

    assert patch.is_empty and patch.not_understood, patch


def test_the_understood_part_is_kept_and_the_rest_reported() -> None:
    patch = read("change the venue to Mumbai and also make it fancier")

    assert patch.changes == {"location": "Mumbai"} and patch.not_understood == ["make it fancier"]


def test_a_passing_word_does_not_change_the_type() -> None:
    assert "category" not in read("start the workshop at 11am").changes


def test_applying_a_patch_keeps_everything_else() -> None:
    updated = apply_patch(CURRENT, PlanPatch(changes={"location": "Mumbai"}, reopen=["food"]))

    assert (updated["location"], updated["food"], updated["food_options"]) == ("Mumbai", None, [])
    assert {k: v for k, v in updated.items() if k not in ("location", "food", "food_options")} == {
        k: v for k, v in CURRENT.items() if k not in ("location", "food", "food_options")
    }
    EventRequirements.model_validate(updated)


def test_every_detail_that_can_be_asked_can_be_cleared() -> None:
    assert set(QUESTION_ORDER) - {"sessions_confirm", "session_order", "description_confirm"} == set(CLEARS)
    for name, cleared in CLEARS.items():
        assert set(cleared) <= set(EventRequirements.model_fields), name
        EventRequirements.model_validate({**CURRENT, **cleared})


@pytest.mark.parametrize("bad", [
    {"changes": {"price": 1}}, {"changes": {"category_id": "x"}}, {"changes": {"organizer_id": "x"}}, {"changes": {"invitation_type": "PIGEON"}},
    {"reopen": ["price"]}, {"extra": 1},
])
def test_a_patch_is_typed(bad: dict) -> None:
    with pytest.raises(ValidationError):
        PlanPatch(**bad)
