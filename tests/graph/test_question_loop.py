"""Phase 7, end to end in the root graph: problems become questions with their reason, answers fix them, and the loop is bounded."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.graph.conversation import nodes as conversation
from app.graph.planning import nodes as planning
from app.graph.planning.validation import requirement_problems
from app.schemas.plan import SessionNameSuggestions
from app.tools.custom.backend import BackendError
from tests.api.harness import Harness
from tests.fake_backend import CATEGORIES, ORGANIZER_ID, USERS

WHAT = "Create a Conference called Soil Summit in Pune on 2031-03-02 from 10am to 5pm for 80 guests, hosted by Soil Trust, contact 9876543210"
REST = "digital invitations, no RSVP, no food preference, no description"
ONE = f"{WHAT}, {REST}, one session"
THREE = f"{WHAT}, {REST}, 3 sessions"


def ids(body: dict) -> list[str]:
    return [q["id"] for q in body["questions"]]


def question(body: dict, name: str) -> dict:
    return next(q for q in body["questions"] if q["id"] == name)


def options(body: dict, name: str) -> list[str]:
    return [o["value"] for o in question(body, name)["options"]]


def suggests(model: MagicMock, *replies: list[str]) -> list:
    """Make the model propose these session names, one reply per call; returns the prompts it was given."""
    seen: list = []
    waiting = list(replies)

    def reply(prompt):
        if "names for the sessions" in str(prompt[0].content):
            seen.append(prompt)
            return SessionNameSuggestions(names=waiting.pop(0) if len(waiting) > 1 else waiting[0])
        raise ConnectionError("no model in tests")

    model.with_structured_output.return_value.invoke.side_effect = reply
    return seen


# ---------------------------------------------------------------- a problem becomes a question, and its answer finishes the plan
@pytest.mark.parametrize(("message", "field", "reason", "answer"), [
    (ONE.replace("Soil Summit", "X" * 60), "title", "3 to 50", "Soil Summit"),
    (ONE.replace("2031-03-02", "2020-03-02"), "date", "passed", "2031-03-02"),
    (ONE.replace("from 10am to 5pm", "from 5pm to 10am"), "end_time", "after the start", "20:00"),
    (f"{WHAT}, digital invitations, with RSVP by 5 March 2031, no food preference, no description, one session", "rsvp_last_date", "between today", "2031-03-01"),
    (f"{WHAT}, digital invitations, no RSVP, food options: {'x' * 120}, no description, one session", "food_options", "at most 100", "Veg"),
    (ONE.replace("80 guests", "9000000 guests"), "expected_guests", "up to 1,000,000", "80"),
    (f"{WHAT}, {REST}. Sessions: Talk 10am-11am; Late 6pm-7pm", "sessions", "outside", "Talk 10am-11am; Late 3pm-4pm"),
])
def test_a_problem_is_asked_with_its_reason_and_then_solved(api: Harness, message: str, field: str, reason: str, answer: str) -> None:
    first = api.send(message).json()

    assert first["status"] == "needs_input" and field in ids(first), first
    assert reason in question(first, field)["text"]
    assert first["plan"] is None

    done = api.answer(first["thread_id"], **{field: answer}).json()

    assert done["status"] == "awaiting_approval", done


def test_two_sessions_with_one_name_are_asked_again(api: Harness) -> None:
    first = api.send(f"{WHAT}, {REST}, several sessions").json()
    again = api.answer(first["thread_id"], sessions="Talk 10am-11am; talk 11am-12pm").json()
    done = api.answer(first["thread_id"], sessions="Talk 10am-11am; Panel 11am-12pm").json()

    assert ids(again) == ["sessions"] and "own name" in question(again, "sessions")["text"]
    assert done["status"] == "awaiting_approval"


def test_a_session_name_too_long_is_asked_not_cut(api: Harness) -> None:
    first = api.send(f"{WHAT}, {REST}, several sessions").json()
    again = api.answer(first["thread_id"], sessions=f"{'x' * 120} 10am-11am").json()

    assert ids(again) == ["sessions"] and "at most 100" in question(again, "sessions")["text"]


def test_too_many_typed_sessions_are_refused_without_failing(api: Harness) -> None:
    first = api.send(f"{WHAT}, {REST}, several sessions").json()
    reply = api.answer(first["thread_id"], sessions="; ".join(f"S{chr(65 + n % 26)}{chr(65 + n // 26)} 10am-11am" for n in range(101)))

    assert reply.status_code == 200 and "at most 100 sessions" in question(reply.json(), "sessions")["text"]


@pytest.mark.parametrize(("choice", "order"), [("TIME", ["Keynote", "Workshop"]), ("LISTED", ["Workshop", "Keynote"])])
def test_the_entry_session_is_the_users_choice(api: Harness, choice: str, order: list[str]) -> None:
    first = api.send(f"{WHAT}, {REST}. Sessions: Workshop 2pm-3pm; Keynote 10am-11am").json()

    assert ids(first) == ["session_order"] and options(first, "session_order") == ["TIME", "LISTED"]
    assert "'Keynote' starts before it" in question(first, "session_order")["text"]
    assert not question(first, "session_order")["allow_custom"]

    done = api.answer(first["thread_id"], session_order=choice).json()

    assert done["status"] == "awaiting_approval", done
    assert [s["title"] for s in done["plan"]["sessions"]] == order
    assert any(f"'{order[0]}' is the entry session" in note for note in done["plan"]["notes"])


def test_an_unclear_order_reply_keeps_the_sessions(api: Harness) -> None:
    first = api.send(f"{WHAT}, {REST}. Sessions: Workshop 2pm-3pm; Keynote 10am-11am").json()
    again = api.answer(first["thread_id"], session_order="whatever").json()
    done = api.answer(first["thread_id"], session_order="by time").json()

    assert ids(again) == ["session_order"]
    assert [s["title"] for s in done["plan"]["sessions"]] == ["Keynote", "Workshop"]


def test_a_new_session_list_has_its_order_checked_again(api: Harness) -> None:
    first = api.send(f"{WHAT}, digital invitations, no RSVP, no food preference. Sessions: Workshop 2pm-3pm; Keynote 10am-11am").json()
    kept = api.answer(first["thread_id"], session_order="LISTED", description="NONE").json()
    assert kept["status"] == "awaiting_approval"

    other = api.send(f"{WHAT}, {REST}. Sessions: Dinner 4pm-5pm; Lunch 1pm-2pm").json()
    assert ids(other) == ["session_order"]


# ---------------------------------------------------------------- the platform changes while the conversation is open
def test_a_type_switched_off_meanwhile_is_asked_again(api: Harness) -> None:
    first = api.send(ONE.replace("no description", "")).json()
    assert ids(first) == ["description"]
    api.backend.categories = [c if c["name"] != "Corporate" else {**c, "isActive": False} for c in CATEGORIES]

    asked = api.answer(first["thread_id"], description="NONE").json()

    assert ids(asked) == ["category"], asked
    assert "is no longer available." in question(asked, "category")["text"]
    assert "Corporate" not in options(asked, "category") and asked["plan"] is None

    done = api.answer(first["thread_id"], category="Charity").json()
    assert done["status"] == "awaiting_approval" and done["plan"]["category"]["name"] == "Charity"


def test_an_organizer_deactivated_meanwhile_is_asked_again(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    first = api.send(ONE.replace("no description", ""), "admin-token", organizer_id=ORGANIZER_ID).json()
    assert ids(first) == ["description"]
    monkeypatch.setitem(USERS, "organizer-token", {**USERS["organizer-token"], "isActive": False})

    asked = api.answer(first["thread_id"], "admin-token", description="NONE").json()

    assert ids(asked) == ["organizer"] and asked["plan"] is None


# ---------------------------------------------------------------- planning hands back what it finds, a limited number of times
def only_planning_finds(monkeypatch: pytest.MonkeyPatch, times: int | None) -> list[int]:
    """Planning's check reports a location problem the conversation does not know of, `times` times (None = always)."""
    calls: list[int] = []

    def check(requirements: dict, platform: Any, now: Any) -> dict[str, str]:
        calls.append(1)
        found = requirement_problems(requirements, now)
        if times is None or len(calls) <= times:
            found["location"] = "The venue was just taken."
        return found

    monkeypatch.setattr(planning, "check_requirements", check)
    return calls


def test_what_planning_finds_is_asked_with_its_reason(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    only_planning_finds(monkeypatch, 1)

    asked = api.send(ONE).json()

    assert asked["status"] == "needs_input" and ids(asked) == ["location"], asked
    assert "The venue was just taken." in question(asked, "location")["text"]
    assert "Location" not in asked["collected"]
    assert api.read(asked["thread_id"]).json()["questions"] == asked["questions"]

    done = api.answer(asked["thread_id"], location="Mumbai").json()

    assert done["status"] == "awaiting_approval" and done["plan"]["location"]["name"] == "Mumbai"
    trace = [step for run in api.runs.documents.values() for step in run.get("node_trace") or []]
    assert trace.count("take_back") == 1 and trace.count("validate_requirements") == 2


def test_a_problem_that_never_goes_away_ends(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = only_planning_finds(monkeypatch, None)
    body = api.send(ONE).json()

    for turn in range(planning.MAX_CORRECTIONS):
        assert body["status"] == "needs_input", body
        body = api.answer(body["thread_id"], location=f"Hall {turn}").json()

    assert body["status"] == "planning_failed" and body["error"]["fields"] == ["location"]
    assert body["plan"] is None and len(calls) == planning.MAX_CORRECTIONS + 1


def test_a_turn_that_fails_during_a_correction_can_be_sent_again(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    only_planning_finds(monkeypatch, 1)
    real, calls = conversation.match_platform_details, []

    def sign_in_expires_on_the_way_back(*args: Any):
        calls.append(1)
        if len(calls) == 2:  # the pass that follows planning's hand-back
            raise BackendError("UNAUTHORIZED", "expired")
        return real(*args)

    monkeypatch.setattr(conversation, "match_platform_details", sign_in_expires_on_the_way_back)
    failed = api.send(ONE)
    thread_ids = [doc["_id"] for doc in api.threads.documents.values()]
    again = api.send("please carry on", thread=thread_ids[0])

    assert failed.status_code == 401
    assert again.status_code == 200 and again.json()["status"] == "awaiting_approval", again.json()
    assert again.json()["plan"]["title"] == "Soil Summit"  # what was said before the failure is kept
    last = max(api.runs.documents.values(), key=lambda run: run["created_at"])
    assert "load_thread" in last["node_trace"] and "take_back" not in last["node_trace"]


def test_a_sign_in_that_expires_while_planning_loses_nothing(api: Harness) -> None:
    first = api.send(ONE.replace("no description", "")).json()
    api.backend.failures["/api/v1/billing/rate"] = 401  # read only by planning
    failed = api.answer(first["thread_id"], description="NONE")
    api.backend.failures.clear()

    again = api.send("please carry on", thread=first["thread_id"])

    assert failed.status_code == 401
    assert again.status_code == 200 and again.json()["status"] == "awaiting_approval", again.json()
    assert again.json()["plan"]["title"] == "Soil Summit"


# ---------------------------------------------------------------- suggested sessions
def test_suggest_them_is_offered_only_for_a_number_without_names(api: Harness) -> None:
    numbered = api.send(THREE).json()
    unnumbered = api.send(f"{WHAT}, {REST}, several sessions").json()
    named = api.send(f"{WHAT}, {REST}, 3 sessions. Sessions: Keynote 10am-11am").json()
    many = api.send(f"{WHAT}, {REST}, 40 sessions").json()

    assert ids(numbered) == ["sessions"] and options(numbered, "sessions") == ["SUGGEST"]
    assert question(numbered, "sessions")["options"][0]["label"] == "Suggest them"
    for body in (unnumbered, named, many):
        assert options(body, "sessions") == [], body


def test_suggested_sessions_are_shown_and_used_only_when_accepted(api: Harness, offline_model: MagicMock) -> None:
    suggests(offline_model, ["Opening", "Field practice", "Closing"])
    first = api.send(THREE).json()

    shown = api.answer(first["thread_id"], sessions="SUGGEST").json()

    assert ids(shown) == ["sessions_confirm"] and options(shown, "sessions_confirm") == ["USE", "NONE"]
    text = question(shown, "sessions_confirm")["text"]
    assert "Opening, 10:00 AM-12:20 PM" in text and "Closing, 2:40 PM-5:00 PM" in text
    assert shown["plan"] is None and shown["collected"]["Sessions"] == "Several"

    done = api.answer(first["thread_id"], sessions_confirm="USE").json()

    assert done["status"] == "awaiting_approval", done
    assert [s["title"] for s in done["plan"]["sessions"]] == ["Opening", "Field practice", "Closing"]
    assert done["plan"]["sessions"][0]["start"].startswith("2031-03-02T10:00")
    assert done["plan"]["sessions"][-1]["end"].startswith("2031-03-02T17:00")
    assert done["plan"]["provenance"]["sessions"] == "user_confirmed"


@pytest.mark.parametrize("reply", ["yes", "Use these"])
def test_a_typed_yes_accepts_the_suggestion(api: Harness, offline_model: MagicMock, reply: str) -> None:
    suggests(offline_model, ["Opening", "Practice", "Closing"])
    first = api.send(THREE).json()
    api.send("suggest them", thread=first["thread_id"])

    done = api.send(reply, thread=first["thread_id"]).json()

    assert done["status"] == "awaiting_approval", done
    assert len(done["plan"]["sessions"]) == 3


def test_a_declined_suggestion_is_not_used_or_offered_again(api: Harness, offline_model: MagicMock) -> None:
    suggests(offline_model, ["Opening", "Practice", "Closing"])
    first = api.send(THREE).json()
    api.answer(first["thread_id"], sessions="SUGGEST")

    asked = api.answer(first["thread_id"], sessions_confirm="NONE").json()

    assert ids(asked) == ["sessions"] and options(asked, "sessions") == []
    done = api.answer(first["thread_id"], sessions="A 10am-11am; B 11am-12pm; C 12pm-1pm").json()
    assert [s["title"] for s in done["plan"]["sessions"]] == ["A", "B", "C"]


def test_a_typed_list_replaces_the_suggestion(api: Harness, offline_model: MagicMock) -> None:
    suggests(offline_model, ["Opening", "Practice", "Closing"])
    first = api.send(THREE).json()
    api.answer(first["thread_id"], sessions="SUGGEST")

    done = api.answer(first["thread_id"], sessions_confirm="Keynote 10am-11am; Panel 11am-12pm").json()

    assert done["status"] == "awaiting_approval", done
    assert [s["title"] for s in done["plan"]["sessions"]] == ["Keynote", "Panel"]


@pytest.mark.parametrize("names", [
    ["Opening", "Closing"],  # too few
    ["Opening", "Opening", "Closing"],  # repeated
    ["Session 1", "Session 2", "Session 3"],  # numbers
    ["Opening", "Keynote by Dr Rao", "Closing"],  # a person nobody mentioned
    ["Opening", "Free lunch", "Closing"],
    ["Opening", "x" * 80, "Closing"],
    ["Opening", "Talks; panels", "Closing"],
])
def test_names_that_add_facts_are_never_offered(api: Harness, offline_model: MagicMock, names: list[str]) -> None:
    seen = suggests(offline_model, names)
    first = api.send(THREE).json()

    asked = api.answer(first["thread_id"], sessions="SUGGEST").json()

    assert len(seen) == 2  # asked once more, then given up
    assert ids(asked) == ["sessions"] and "could not suggest" in question(asked, "sessions")["text"]
    assert options(asked, "sessions") == []


def test_without_a_model_the_user_lists_the_sessions(api: Harness) -> None:
    first = api.send(THREE).json()

    asked = api.answer(first["thread_id"], sessions="SUGGEST").json()

    assert ids(asked) == ["sessions"] and "could not suggest" in question(asked, "sessions")["text"]


def test_changed_times_move_the_suggestion_and_keep_the_names(api: Harness, offline_model: MagicMock) -> None:
    seen = suggests(offline_model, ["Opening", "Practice", "Closing"])
    first = api.send(THREE).json()
    api.answer(first["thread_id"], sessions="SUGGEST")

    shown = api.send("actually it ends at 1pm", thread=first["thread_id"]).json()

    assert ids(shown) == ["sessions_confirm"], shown
    assert "Closing, 12:00 PM-1:00 PM" in question(shown, "sessions_confirm")["text"]
    assert len(seen) == 1  # the names are not asked for again
    done = api.answer(first["thread_id"], sessions_confirm="USE").json()
    assert done["plan"]["sessions"][-1]["end"].startswith("2031-03-02T13:00")


def test_asking_for_suggestions_without_a_number_asks_how_many(api: Harness) -> None:
    first = api.send(f"{WHAT}, {REST}, several sessions").json()

    again = api.answer(first["thread_id"], sessions="suggest them").json()

    assert ids(again) == ["sessions"] and "how many sessions" in question(again, "sessions")["text"]


def test_a_suggestion_waits_while_the_events_times_are_wrong(api: Harness, offline_model: MagicMock) -> None:
    suggests(offline_model, ["Opening", "Practice", "Closing"])
    first = api.send(THREE).json()
    api.answer(first["thread_id"], sessions="SUGGEST")

    broken = api.send("actually it ends at 9am", thread=first["thread_id"]).json()
    assert "end_time" in ids(broken) and "sessions_confirm" not in ids(broken), broken

    fixed = api.answer(first["thread_id"], end_time="16:00").json()

    assert ids(fixed) == ["sessions_confirm"], fixed
    assert "Closing, 2:00 PM-4:00 PM" in question(fixed, "sessions_confirm")["text"]
