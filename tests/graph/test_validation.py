"""Phase 7: every rule the platform applies is checked by code, and anything the user can put right comes back as a question."""

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.graph.planning.validation import (
    MAX_EXPECTED_GUESTS,
    STILL_NEEDED,
    check_requirements,
    in_time_order,
    platform_rule_problems,
    requirement_problems,
    session_slots,
    stored_length,
    suggested_sessions,
)
from app.schemas.tools import Category, CurrentUser, Organizer, Subcategory
from app.services.platform import Platform

NOW = datetime(2030, 6, 1, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
TODAY = NOW.date()
GOOD = {
    "title": "Soil Summit", "category": "Conference", "date": "15 December 2031", "start_time": "10:00", "end_time": "17:00",
    "location": "Pune", "host_name": "Soil Trust", "contact_number": "9876543210", "invitation_type": "DIGITAL", "rsvp": False,
    "food": False, "session_choice": "SINGLE", "expected_guests_skipped": True, "description_choice": "NONE",
}


def session(name: str, start: str | None = "10:00", end: str | None = "11:00", **extra: Any) -> dict[str, Any]:
    return {"name": name, "start_time": start, "end_time": end, **extra}


def several(*sessions: dict, **extra: Any) -> dict[str, Any]:
    return {**GOOD, "session_choice": "MULTIPLE", "sessions": list(sessions), **extra}


def problems(requirements: dict, **kwargs: Any) -> dict[str, str]:
    return requirement_problems(requirements, NOW, **kwargs)


def test_good_details_have_no_problems() -> None:
    assert problems(GOOD) == {}
    assert check_requirements(GOOD, Platform(), NOW) == {}


@pytest.mark.parametrize(("change", "field", "words"), [
    ({"title": "ab"}, "title", "3 to 50"),
    ({"title": "x" * 51}, "title", "3 to 50"),
    ({"location": "x" * 51}, "location", "at most 50"),
    ({"host_name": "x" * 101}, "host_name", "at most 100"),
    ({"description": "x" * 181}, "description", "at most 180"),
    ({"contact_number": "12345"}, "contact_number", "10 digits"),
    ({"expected_guests": MAX_EXPECTED_GUESTS + 1}, "expected_guests", "up to 1,000,000"),
    ({"food": True, "food_options": [f"Choice {n}" for n in range(51)]}, "food_options", "at most 50"),
    ({"food": True, "food_options": ["x" * 101]}, "food_options", "at most 100"),
    ({"start_time": "six"}, "start_time", "could not read"),
    ({"end_time": "25:00"}, "end_time", "could not read"),
    ({"date": "someday"}, "date", "as a date"),
    ({"date": "31 February 2031"}, "date", "as a date"),
    ({"date": "1 January 2030"}, "date", "passed"),
    ({"date": "2030-06-01", "start_time": "09:00"}, "start_time", "passed"),
    ({"end_time": "09:00"}, "end_time", "after the start"),
    ({"end_time": "10:00"}, "end_time", "after the start"),
    ({"rsvp": True, "rsvp_last_date": "16 December 2031"}, "rsvp_last_date", "between today and the end"),
    ({"rsvp": True, "rsvp_last_date": "1 May 2030"}, "rsvp_last_date", "between today and the end"),
    ({"rsvp": True, "rsvp_last_date": "soon"}, "rsvp_last_date", "as a date"),
])
def test_each_value_rule(change: dict, field: str, words: str) -> None:
    found = problems({**GOOD, **change})

    assert list(found) == [field]
    assert words in found[field]


@pytest.mark.parametrize(("sessions", "words"), [
    ([session(f"S{n}") for n in range(101)], "at most 100 sessions"),
    ([session(" ")], "needs a name"),
    ([session("x" * 101)], "at most 100 characters"),
    ([session("Talk"), session("talk")], "appears twice"),
    ([session("Talk", description="x" * 501)], "at most 500"),
    ([session("Talk", start="ten")], "read the times"),
    ([session("Talk", date="someday")], "read the date"),
    ([session("Talk", "12:00", "11:00")], "must end after it starts"),
    ([session("Talk", "09:00", "11:00")], "outside"),
    ([session("Talk", "16:00", "18:00")], "outside"),
    ([session("Talk", date="16 December 2031")], "outside"),
])
def test_each_session_rule(sessions: list[dict], words: str) -> None:
    found = problems(several(*sessions))

    assert list(found) == ["sessions"]
    assert words in found["sessions"]


def test_sessions_of_a_longer_event_need_their_date() -> None:
    requirements = several(session("Talk"), date="15-17 December 2031")

    assert "give the date" in problems(requirements)["sessions"]
    assert problems(several(session("Talk", date="16 December 2031"), date="15-17 December 2031")) == {}


def test_sessions_wait_for_the_events_own_times_to_make_sense() -> None:
    assert list(problems(several(session("Talk"), end_time="09:00"))) == ["end_time"]


def test_lengths_are_counted_as_the_backend_counts_them() -> None:
    assert stored_length("🎉" * 26) == 52 and stored_length("সম্মেলন") == len("সম্মেলন")
    # the request validators count characters
    assert problems({**GOOD, "title": "🎉" * 50, "location": "🎉" * 50, "description": "🎉" * 180}) == {}
    assert list(problems({**GOOD, "title": "🎉" * 51})) == ["title"]
    # the database counts the host name and session names, where an emoji takes two
    assert problems({**GOOD, "host_name": "🎉" * 50}) == {}
    assert "count as two" in problems({**GOOD, "host_name": "🎉" * 51})["host_name"]
    assert "count as two" in problems(several(session("🎉" * 51)))["sessions"]


def test_rules_do_not_apply_to_what_nobody_is_asked() -> None:
    off = {**GOOD, "rsvp": True, "rsvp_last_date": "soon", "food": True, "food_options": ["x" * 101]}

    assert problems({**off, "invitation_type": "PRINT"}) == {}
    assert problems(off, rsvp_offered=False, food_offered=False) == {}


def test_the_entry_session_is_confirmed_when_it_is_not_the_earliest() -> None:
    listed = several(session("Workshop", "14:00", "15:00"), session("Keynote", "10:00", "11:00"))

    found = problems(listed)
    assert list(found) == ["session_order"]
    assert "'Workshop'" in found["session_order"] and "'Keynote' starts before it" in found["session_order"]
    assert problems({**listed, "session_order_confirmed": True}) == {}
    assert [s["name"] for s in in_time_order(listed, TODAY)] == ["Keynote", "Workshop"]
    # a list in time order, or two sessions that start together, are not questioned
    assert problems(several(session("A"), session("B", "11:00", "12:00"))) == {}
    assert problems(several(session("A"), session("B"))) == {}
    # nor is a list that is still short of the number asked for
    assert "session_order" not in problems({**listed, "session_count": 3})


# ---------------------------------------------------------------- the platform's own rules
CATEGORIES = [
    Category(_id="c1", name="Corporate", subcategories=(Subcategory(_id="s1", name="Conference"),)),
    Category(_id="c2", name="Charity"),
]


class KnownPlatform(Platform):
    def __init__(self, role: str = "ORGANIZER", organizers: tuple[str, ...] = ("o1",), categories: list[Category] | None = CATEGORIES) -> None:
        self.user = CurrentUser(_id="o1" if role == "ORGANIZER" else "a1", fullName="Someone", role=role)
        self._organizers, self._categories = organizers, categories

    def categories(self) -> list[Category] | None:
        return self._categories

    def organizer(self, organizer_id: str) -> Organizer | None:
        return Organizer(_id=organizer_id, fullName="Asha") if organizer_id in self._organizers else None


CHOSEN = {"category": "Corporate", "category_id": "c1", "subcategory": "Conference", "subcategory_id": "s1"}


def test_the_type_must_still_be_active() -> None:
    platform = KnownPlatform()

    assert platform_rule_problems(CHOSEN, platform) == {}
    assert platform_rule_problems({"category": "Charity", "category_id": "c2"}, platform) == {}
    assert "not an active type" in platform_rule_problems({"category": "Retired", "category_id": "c9"}, platform)["category"]
    assert "not an active type" in platform_rule_problems({"category": "Corporate"}, platform)["category"]
    assert list(platform_rule_problems({**CHOSEN, "subcategory_id": "s9"}, platform)) == ["subcategory"]
    assert list(platform_rule_problems({**CHOSEN, "subcategory_id": None}, platform)) == ["subcategory"]
    assert list(platform_rule_problems({"category": "Charity", "category_id": "c2", "subcategory_id": "s1"}, platform)) == ["category"]


def test_an_administrators_organizer_must_still_be_active() -> None:
    admin = KnownPlatform("ADMIN")

    assert platform_rule_problems({"organizer_id": "o1"}, admin) == {}
    assert list(platform_rule_problems({"organizer_id": "gone"}, admin)) == ["organizer"]
    assert list(platform_rule_problems({}, admin)) == ["organizer"]
    assert platform_rule_problems({"organizer_id": "gone"}, KnownPlatform()) == {}


def test_what_cannot_be_read_is_not_judged() -> None:
    assert platform_rule_problems({"category": "Anything"}, Platform()) == {}
    assert platform_rule_problems({"category": "Anything"}, KnownPlatform(categories=None)) == {}
    assert platform_rule_problems({"category": "Anything"}, KnownPlatform(categories=[])) == {}


def test_the_full_check_lists_missing_unusable_and_refused_details() -> None:
    found = check_requirements({**GOOD, **CHOSEN, "title": None, "contact_number": "1", "category_id": "c9"}, KnownPlatform(), NOW)

    assert found["title"] == STILL_NEEDED
    assert set(found) == {"title", "contact_number", "category"}


# ---------------------------------------------------------------- sharing the event out between suggested sessions
def slots(count: int, **change: Any) -> list[tuple] | None:
    found = session_slots({**GOOD, "session_count": count, **change}, TODAY)
    return None if found is None else [(s["date"], s["start_time"], s["end_time"]) for s in found]


def test_the_event_is_shared_out_evenly_and_the_last_session_takes_the_rest() -> None:
    assert slots(1) == [(None, "10:00", "17:00")]
    assert slots(2) == [(None, "10:00", "13:30"), (None, "13:30", "17:00")]
    assert slots(3, end_time="11:00") == [(None, "10:00", "10:20"), (None, "10:20", "10:40"), (None, "10:40", "11:00")]
    assert slots(4, end_time="12:10") == [(None, "10:00", "10:30"), (None, "10:30", "11:00"), (None, "11:00", "11:30"), (None, "11:30", "12:10")]


def test_a_longer_event_spreads_the_sessions_over_its_days() -> None:
    assert slots(3, date="15-16 December 2031") == [
        ("2031-12-15", "10:00", "13:30"), ("2031-12-15", "13:30", "17:00"), ("2031-12-16", "10:00", "17:00"),
    ]
    assert slots(2, date="15-17 December 2031") == [("2031-12-15", "10:00", "17:00"), ("2031-12-16", "10:00", "17:00")]


def test_sessions_after_midnight_carry_the_next_date() -> None:
    night = {"start_time": "22:00", "end_time": "02:00", "ends_next_day": True}

    assert slots(2, **night) is None  # the first would cross midnight
    assert slots(2, start_time="22:00", end_time="01:00", ends_next_day=True) is None
    assert slots(2, start_time="20:00", end_time="04:00", ends_next_day=True) is None  # the first would end at midnight exactly
    assert slots(3, start_time="23:00", end_time="00:30", ends_next_day=True) is None


@pytest.mark.parametrize("change", [
    {"session_count": None}, {"session_count": 13}, {"session_count": 5, "end_time": "11:00"}, {"end_time": "09:00"}, {"date": None},
    {"session_count": 2, "date": "15-16 December 2031", "start_time": "20:00", "end_time": "02:00", "ends_next_day": True},
])
def test_no_suggestion_when_there_is_no_room_for_one(change: dict) -> None:
    assert session_slots({**GOOD, "session_count": 2, **change}, TODAY) is None


@pytest.mark.parametrize(("count", "change"), [
    (2, {}), (7, {}), (12, {}), (5, {"date": "15-19 December 2031"}), (9, {"date": "15-16 December 2031"}),
])
def test_every_suggestion_passes_the_session_rules(count: int, change: dict) -> None:
    requirements = {**GOOD, **change, "session_choice": "MULTIPLE", "session_count": count}
    requirements["suggested_session_names"] = [f"Part {chr(65 + n)}" for n in range(count)]

    offered = suggested_sessions(requirements, date(2030, 6, 1))

    assert offered and len(offered) == count
    assert problems({**requirements, "sessions": offered}) == {}


def test_a_suggestion_needs_as_many_names_as_sessions() -> None:
    assert suggested_sessions({**GOOD, "session_count": 3, "suggested_session_names": ["One"]}, TODAY) is None
    assert suggested_sessions({**GOOD, "session_count": 2, "suggested_session_names": ["Same", "same"]}, TODAY) is None
