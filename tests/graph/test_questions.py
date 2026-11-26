"""The assistant asks for what is missing, never for what was already said, and never fills a detail in itself."""

from datetime import date
from unittest.mock import MagicMock

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from app.graph.conversation.answers import match_option, read_answer
from app.graph.conversation.graph import build_conversation_graph
from app.graph.conversation.grounding import (
    candidates_from,
    parse_sessions,
    read_by_rules,
)
from app.graph.conversation.questions import MAX_QUESTIONS_PER_ROUND
from app.schemas.plan import PlanSuggestions
from app.schemas.requirements import EventRequirements
from app.utils.dates import date_choices, read_times

TODAY = date(2026, 11, 26)
RICH = (
    "Create a Conference called Soil Summit in Pune on 2031-03-02 from 10am to 5pm for 80 guests, hosted by Soil Trust, "
    "contact 9876543210"
)
REST = "digital invitations, no RSVP, no food preference, one session"


class Conversation:
    def __init__(self, first: str, thread: str = "q") -> None:
        self.graph = build_conversation_graph(checkpointer=MemorySaver())
        self.config = {"configurable": {"thread_id": thread}}
        self.result = self.graph.invoke({"user_id": "u", "user_request": first}, config=self.config)

    @property
    def asked(self) -> dict:
        return self.result["__interrupt__"][0].value

    @property
    def ids(self) -> list[str]:
        return [question["id"] for question in self.asked["questions"]]

    def question(self, name: str) -> dict:
        return next(q for q in self.asked["questions"] if q["id"] == name)

    def options(self, name: str) -> list[str]:
        return [o["value"] for o in self.question(name)["options"]]

    def answer(self, message: str = "", **answers: str) -> "Conversation":
        self.result = self.graph.invoke(Command(resume={"message": message, "answers": answers}), config=self.config)
        return self

    @property
    def requirements(self) -> dict:
        return self.graph.get_state(self.config).values["requirements"]


# ---------------------------------------------------------------- only what is missing
def test_details_already_given_are_not_asked_again() -> None:
    talk = Conversation(RICH)

    assert talk.asked["missing_fields"] == ["invitation_type", "session_choice", "description"]
    assert talk.ids == talk.asked["missing_fields"]
    assert talk.asked["collected"]["Event name"] == "Soil Summit"
    assert talk.asked["collected"]["Expected guests"] == "80"
    assert "So far I have:" in talk.asked["question"]


def test_a_request_that_says_everything_is_not_asked_anything() -> None:
    talk = Conversation(f"{RICH}, {REST}, no description")

    assert talk.result["status"] == "ready_for_planning"


def test_nothing_is_filled_in_for_the_user() -> None:
    talk = Conversation("create an event")

    assert not any(value for value in talk.requirements.values())
    assert len(talk.ids) == MAX_QUESTIONS_PER_ROUND
    assert talk.ids == ["title", "category", "date", "start_time"]


def test_each_round_asks_for_the_next_missing_details_only() -> None:
    talk = Conversation("create an event").answer(title="Soil Summit", date="2 March 2031")

    assert talk.ids == ["category", "start_time", "end_time", "location"]


def test_one_typed_reply_can_answer_more_than_was_asked() -> None:
    talk = Conversation("create an event")

    talk.answer("It is a Conference called Soil Summit in Pune on 2 March 2031 from 10am to 5pm, digital invitations, one session")

    assert talk.asked["missing_fields"] == ["host_name", "contact_number", "rsvp", "food", "expected_guests", "description"]


def test_a_reply_that_fits_no_single_question_is_not_guessed() -> None:
    talk = Conversation("create an event").answer("Pune")

    assert talk.requirements["title"] is None and talk.requirements["location"] is None
    assert "could not tell which question" in talk.asked["question"]


# ---------------------------------------------------------------- unclear is asked, not decided
@pytest.mark.parametrize(("phrase", "choices"), [
    ("2031-03-02", None), ("2 March 2031", None), ("tomorrow", None), ("25/12/2031", None), ("2-3 March 2031", None),
    ("5 March", ["2027-03-05", "2028-03-05"]),
    ("03/04/2027", ["2027-04-03", "2027-03-04"]),
    ("next Friday", ["2026-11-27", "2026-12-04"]),
    ("2 March to 4 March", ["2027-03-02 to 2027-03-04", "2028-03-02 to 2028-03-04"]),
])
def test_which_dates_need_confirming(phrase: str, choices: list[str] | None) -> None:
    found = date_choices(phrase, TODAY)

    assert (None if found is None else [value for value, _ in found]) == choices


def test_a_date_without_a_year_is_confirmed_before_it_counts() -> None:
    talk = Conversation("Create a Meetup called Soil Talk in Pune on 5 March")

    assert talk.requirements["date"] is None
    assert talk.question("date")["text"] == "You wrote '5 March'. Which date exactly?"
    assert len(talk.options("date")) == 2
    talk.answer(date=talk.options("date")[0])
    assert talk.requirements["date"] and "date" not in talk.asked["missing_fields"]


@pytest.mark.parametrize(("text", "start", "end", "unclear"), [
    ("at 6pm", "18:00", None, []), ("from 10am to 5pm", "10:00", "17:00", []), ("18:00-22:00", "18:00", "22:00", []),
    ("ends at 9pm", None, "21:00", []), ("starts at 10am and ends by 5pm", "10:00", "17:00", []), ("6 to 8pm", "18:00", "20:00", []),
    ("at 6:00", None, None, ["start"]), ("at 06:00", "06:00", None, []),
])
def test_which_times_are_taken(text: str, start: str | None, end: str | None, unclear: list[str]) -> None:
    times = read_times(text)

    assert (times.start and f"{times.start:%H:%M}", times.end and f"{times.end:%H:%M}", list(times.unclear)) == (start, end, unclear)


def test_a_time_that_could_be_morning_or_evening_is_asked() -> None:
    talk = Conversation("Create a Meetup called Soil Talk in Pune on 2031-03-02 at 6:00")

    assert talk.requirements["start_time"] is None
    assert talk.options("start_time") == ["06:00", "18:00"]


@pytest.mark.parametrize("text", ["create a tech meetup", "plan a meetup"])
def test_a_description_of_an_event_is_not_taken_as_its_name(text: str) -> None:
    assert read_by_rules(text).title is None


def test_a_likely_name_is_offered_for_confirmation() -> None:
    talk = Conversation("create a tech meetup")

    assert talk.requirements["title"] is None
    assert talk.options("title") == ["tech meetup"]


def test_what_only_the_model_read_is_offered_not_taken(offline_model: MagicMock) -> None:
    offline_model.with_structured_output.return_value.invoke.side_effect = None
    offline_model.with_structured_output.return_value.invoke.return_value = EventRequirements(location="salt lake", host_name="soil people")

    found = candidates_from(EventRequirements(location="salt lake"), "a meetup near salt lake", TODAY)
    talk = Conversation("create a meetup near salt lake by the soil people")

    assert [o["value"] for o in found["location"]["options"]] == ["salt lake"]
    assert talk.requirements["location"] is None and talk.requirements["host_name"] is None


# ---------------------------------------------------------------- answering
@pytest.mark.parametrize("reply", ["Digital (e-mail and WhatsApp)", "DIGITAL", "1", "digital please"])
def test_a_single_question_is_answered_by_option_number_or_words(reply: str) -> None:
    talk = Conversation(f"{RICH}, no RSVP, no food preference, one session, no description")
    assert talk.ids == ["invitation_type"]

    talk.answer(reply)

    assert talk.requirements["invitation_type"] == "DIGITAL"


def test_yes_and_no_lead_to_the_follow_up_questions() -> None:
    talk = Conversation(f"{RICH}, digital invitations, one session, no description")
    assert talk.ids == ["rsvp", "food"]

    talk.answer(rsvp="Yes", food="yes: veg, jain")

    assert talk.ids == ["rsvp_last_date"]
    assert talk.options("rsvp_last_date") == ["2031-03-01", "2031-02-27", "2031-03-02"]
    assert talk.requirements["food_options"] == ["veg", "jain"]
    assert talk.answer(rsvp_last_date="2031-03-01").result["status"] == "ready_for_planning"


@pytest.mark.parametrize(("name", "value", "reason"), [
    ("start_time", "6", "could not read"), ("start_time", "6:00", "morning or the evening"), ("date", "someday", "could not read"),
    ("invitation_type", "pigeon", "Choose Digital"), ("rsvp", "maybe", "Yes or No"), ("expected_guests", "many", "number of guests"),
    ("sessions", "Keynote at ten", "start time and an end time"), ("location", "1", "not only numbers"), ("title", "not sure", "need this"), ("food_options", "none", "at least one"),
])
def test_an_answer_that_cannot_be_read_is_not_applied(name: str, value: str, reason: str) -> None:
    changes, again = read_answer(name, value, {}, TODAY)

    assert name not in changes and reason in again["note"]


def test_an_unreadable_answer_is_asked_again_with_the_reason() -> None:
    talk = Conversation(f"{RICH}, {REST.replace(', one session', '')}, no description")

    talk.answer(session_choice="perhaps")

    assert talk.ids == ["session_choice"]
    assert "Please" in talk.question("session_choice")["text"] or "Choose" in talk.question("session_choice")["text"]


def test_a_session_list_is_checked_against_the_events_times() -> None:
    talk = Conversation(f"{RICH}, digital invitations, no RSVP, no food preference, no description").answer(session_choice="MULTIPLE")
    assert talk.ids == ["sessions"]

    talk.answer(sessions="Keynote 10am-11am; Dinner 7pm-9pm")
    assert "outside the event" in talk.question("sessions")["text"]

    talk.answer("Keynote 10am-11am; Lunch talk 1pm-2pm")
    assert talk.result["status"] == "ready_for_planning"


def test_asking_for_three_sessions_and_listing_two_is_asked() -> None:
    talk = Conversation(f"{RICH}, digital invitations, no RSVP, no food preference, no description, 3 sessions. Sessions: Keynote 10am-11am; Talk 11am-12pm")

    assert talk.ids == ["sessions"] and "You asked for 3" in talk.question("sessions")["text"]


def test_a_new_unclear_date_replaces_the_old_one_with_a_question() -> None:
    talk = Conversation(RICH)

    talk.answer("actually make it 9 April")

    assert talk.requirements["date"] is None and "date" in talk.ids


def test_a_suggested_description_needs_a_yes(offline_model: MagicMock) -> None:
    suggestion = "A conference about soil in Pune."

    def reply(prompt):
        if "short description" in str(prompt[0].content):
            return PlanSuggestions(description=suggestion)
        raise ConnectionError("no model in tests")

    offline_model.with_structured_output.return_value.invoke.side_effect = reply
    talk = Conversation(f"{RICH}, {REST}").answer(description="SUGGEST")

    assert talk.ids == ["description_confirm"] and suggestion in talk.question("description_confirm")["text"]
    assert talk.requirements["description"] is None

    talk.answer(description_confirm="USE")
    assert talk.result["requirements"]["description"] == suggestion


def test_a_suggestion_with_invented_facts_is_not_offered(offline_model: MagicMock) -> None:
    def reply(prompt):
        if "short description" in str(prompt[0].content):
            return PlanSuggestions(description="Join 500 farmers, free lunch included.")
        raise ConnectionError("no model in tests")

    offline_model.with_structured_output.return_value.invoke.side_effect = reply
    talk = Conversation(f"{RICH}, {REST}").answer(description="SUGGEST")

    assert talk.ids == ["description"] and "could not write a suggestion" in talk.question("description")["text"]
    assert talk.options("description") == ["NONE"]


def test_option_matching() -> None:
    question = {"type": "choice", "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]}

    assert [match_option(question, text) for text in ("YES", "no.", "2", "5", "maybe")] == ["yes", "no", "no", None, None]


def test_a_session_list_needs_distinct_names_and_clear_times() -> None:
    assert parse_sessions("Talk 10am-11am; talk 11am-12pm")[1] == "Each session needs its own name."
    assert "am or pm" in parse_sessions("Talk 6:00-7:00")[1]


# ---------------------------------------------------------------- typed replies land where they belong, or are asked
def test_an_unreadable_session_list_is_asked_again() -> None:
    talk = Conversation(f"{RICH}, digital invitations, no RSVP, no food preference, no description").answer(session_choice="MULTIPLE")

    talk.answer(sessions="Keynote at ten")

    assert talk.ids == ["sessions"] and "start time and an end time" in talk.question("sessions")["text"]


def test_a_typed_session_list_does_not_change_the_events_times() -> None:
    talk = Conversation(f"{RICH}, digital invitations, no RSVP, no food preference").answer(session_choice="MULTIPLE")
    assert talk.ids == ["sessions", "description"]

    talk.answer("Keynote 10am-11am; Talk 11am-12pm")

    assert (talk.requirements["start_time"], talk.requirements["end_time"]) == ("10:00", "17:00")
    assert [s["name"] for s in talk.requirements["sessions"]] == ["Keynote", "Talk"]


def test_sessions_listed_in_the_first_message_keep_the_event_times_open() -> None:
    found = read_by_rules("Plan a summit. Sessions: Keynote 10am-11am; Talk 11am-12pm")

    assert (found.start_time, found.end_time, len(found.sessions)) == (None, None, 2)


@pytest.mark.parametrize("reply", ["5pm", "at 5pm", "17:00"])
def test_a_lone_time_answers_the_only_open_time_question(reply: str) -> None:
    talk = Conversation("Create a Conference called Soil Summit in Pune on 2031-03-02 at 10am")
    assert talk.ids[0] == "end_time"

    talk.answer(reply)

    assert (talk.requirements["start_time"], talk.requirements["end_time"]) == ("10:00", "17:00")


@pytest.mark.parametrize("reply", ["6pm", "2 March 2031", "80"])
def test_a_lone_value_with_no_single_place_is_not_guessed(reply: str) -> None:
    # "6pm" could start or end it; the date is already known; the guest count is not being asked
    talk = Conversation("create an event on 2031-04-05")
    talk.answer(title="Soil Summit")
    assert {"start_time", "end_time"} <= set(talk.ids)
    before = dict(talk.requirements)

    talk.answer(reply)

    assert talk.requirements == before
    assert "could not tell which question" in talk.asked["question"]


def test_a_lone_date_goes_to_the_response_date_when_that_is_what_is_asked() -> None:
    talk = Conversation(f"{RICH}, digital invitations, rsvp yes, no food preference")

    talk.answer("2031-02-20")

    assert (talk.requirements["date"], talk.requirements["rsvp_last_date"]) == ("2031-03-02", "2031-02-20")


def test_a_response_date_does_not_matter_for_printed_cards() -> None:
    talk = Conversation(f"{RICH}, print only, RSVP by 9 March 2031, one session, no description")

    assert talk.result["status"] == "ready_for_planning"
