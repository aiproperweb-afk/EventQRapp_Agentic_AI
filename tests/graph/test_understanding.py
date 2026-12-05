"""Details read from a message in any language: only what the user's words show is taken, and the rest is offered to confirm."""

from datetime import date
from unittest.mock import MagicMock

import pytest

from app.graph.conversation import nodes
from app.graph.conversation.understanding import (
    Detail,
    UnderstoodDetails,
    read_details,
    referred_answers,
    sort_details,
)

TODAY = date(2026, 12, 5)
TAMIL = "கோடை விழா என்ற மாநாடு, சென்னை, 200 விருந்தினர்கள், மார்ச் 15"


def _model(*details: tuple[str, str, str]) -> MagicMock:
    model = MagicMock()
    model.with_structured_output.return_value.invoke.return_value = UnderstoodDetails(
        details=[Detail(field=f, value=v, quote=q) for f, v, q in details]
    )
    return model


def test_a_detail_without_the_users_words_is_dropped():
    model = _model(("location", "Mumbai", "Mumbai"), ("location", "சென்னை", "சென்னை"), ("organizer", "Acme", "சென்னை"))
    read = read_details(model, TAMIL, TODAY)
    assert [(d.field, d.value) for d in read] == [("location", "சென்னை")]


def test_own_words_and_digits_are_taken_and_dates_are_confirmed():
    read = read_details(
        _model(("title", "கோடை விழா", "கோடை விழா"), ("expected_guests", "200", "200 விருந்தினர்கள்"), ("date", "2027-03-15", "மார்ச் 15")),
        TAMIL, TODAY,
    )
    taken, confirm = sort_details(read, TAMIL, TODAY)
    assert taken == {"title": "கோடை விழா", "expected_guests": "200"}
    assert confirm["date"]["options"][0]["value"] == "2027-03-15"


def test_what_cannot_be_checked_is_offered_not_filled():
    message = "दो सौ मेहमान, शाम छह बजे, पुणे"
    read = read_details(
        _model(("expected_guests", "200", "दो सौ"), ("start_time", "18:00", "शाम छह बजे"), ("location", "Pune", "पुणे")), message, TODAY
    )
    taken, confirm = sort_details(read, message, TODAY)
    assert taken == {}
    assert confirm["expected_guests"]["options"][0]["value"] == "200"
    assert confirm["start_time"]["options"][0]["value"] == "18:00"
    assert [o["value"] for o in confirm["location"]["options"]] == ["Pune", "पुणे"]


@pytest.mark.parametrize("detail", [("date", "2020-01-01", "x"), ("date", "soon", "x"), ("start_time", "25:00", "x"), ("contact_number", "12", "x"), ("title", "me", "x me")])
def test_unusable_readings_are_ignored(detail):
    message = "x me"
    assert sort_details([Detail(field=detail[0], value=detail[1], quote=detail[2])], message, TODAY) == ({}, {})


def test_pointing_at_the_screen_answers_it():
    contact = {"id": "contact_number", "options": [{"value": "9831098310", "label": "9831098310 (my number)"}]}
    host = {"id": "host_name", "options": [{"value": "Green Trust", "label": "Green Trust"}]}
    assert referred_answers([contact, host], "use my number and we are hosting") == {"contact_number": "9831098310", "host_name": "Green Trust"}
    rsvp = {"id": "rsvp", "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]}
    assert referred_answers([rsvp], "the second one") == {"rsvp": "no"}
    assert referred_answers([contact], "98310 98310") == {}


def test_details_beyond_the_question_are_kept(monkeypatch):
    reply = "Pune, and Riya Sen is hosting it for 150 people"
    monkeypatch.setattr(
        nodes, "get_chat_model",
        lambda: _model(("location", "Pune", "Pune"), ("host_name", "Riya Sen", "Riya Sen is hosting"), ("expected_guests", "150", "150 people")),
    )
    out = nodes.apply_answers({
        "pending_questions": [{"id": "location", "type": "text", "text": "In which city?", "options": []}],
        "requirements": {}, "candidates": {}, "answers": {}, "user_request": reply,
    })
    req = out["requirements"]
    assert (req["location"], req["host_name"], req["expected_guests"]) == ("Pune", "Riya Sen", 150)


def test_a_first_message_in_another_language_fills_the_form(monkeypatch):
    monkeypatch.setattr(nodes, "get_chat_model", lambda: _model(("title", "கோடை விழா", "கோடை விழா"), ("location", "சென்னை", "சென்னை")))
    out = nodes.extract_requirements({"user_request": TAMIL, "requirements": {}})
    assert out["requirements"]["title"] == "கோடை விழா"
    assert out["requirements"]["location"] == "சென்னை"
    assert out["requirements"]["date"] is None


@pytest.mark.parametrize(("said", "meant"), [("हाँ", True), ("না", False)])
def test_a_one_word_yes_or_no_in_hindi_or_bengali(said, meant):
    out = nodes.apply_answers({
        "pending_questions": [{"id": "rsvp", "type": "choice", "text": "RSVP?", "options": [{"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"}]}],
        "requirements": {}, "candidates": {}, "answers": {}, "user_request": said,
    })
    assert out["requirements"]["rsvp"] is meant


def test_choices_and_types_the_words_do_not_support_are_left_to_be_asked():
    message = "a bash called Glow Night in Pune"
    invented = [
        Detail(field=f, value=v, quote="a bash")
        for f, v in (("invitation_type", "BOTH"), ("rsvp", "yes"), ("session_choice", "SINGLE"), ("description", "NONE"), ("category", "Wedding"))
    ]
    assert sort_details(invented, message, TODAY) == ({}, {})
    said = [Detail(field="invitation_type", value="DIGITAL", quote="डिजिटल"), Detail(field="category", value="Conference", quote="conferencia")]
    assert sort_details(said, "una conferencia, डिजिटल", TODAY)[0] == {"invitation_type": "DIGITAL", "category": "Conference"}


CONTACT = {"id": "contact_number", "type": "text", "text": "Contact number?", "options": [{"value": "9831098310", "label": "9831098310 (my number)"}]}
HOST = {"id": "host_name", "type": "text", "text": "Who is hosting?", "options": [{"value": "Green Trust", "label": "Green Trust"}]}


@pytest.mark.parametrize("said", ["my number is 98765 43210", "my company is Blue Hall", "my organisation Blue Hall"])
def test_a_stated_number_or_name_is_not_swapped_for_the_accounts_own(said):
    assert referred_answers([CONTACT, HOST], said) == {}


@pytest.mark.parametrize("said", ["my company", "hosted by my organisation", "my organisation is hosting"])
def test_naming_ones_own_organisation_still_answers(said):
    assert referred_answers([HOST], said) == {"host_name": "Green Trust"}


def test_a_number_is_checked_against_its_own_words():
    message = "two people on 2 March"
    assert sort_details([Detail(field="expected_guests", value="2", quote="two people")], message, TODAY)[0] == {}


def _apply(monkeypatch, pending, reply, *details, requirements=None):
    monkeypatch.setattr(nodes, "get_chat_model", lambda: _model(*details))
    return nodes.apply_answers({"pending_questions": pending, "requirements": requirements or {}, "candidates": {}, "answers": {}, "user_request": reply})


def test_a_short_reply_that_points_at_the_screen_keeps_what_else_it_says(monkeypatch):
    out = _apply(monkeypatch, [HOST], "I am hosting at Pune", ("location", "Pune", "at Pune"))
    assert (out["requirements"]["host_name"], out["requirements"]["location"]) == ("Green Trust", "Pune")


def test_words_of_a_session_list_never_become_the_events_time_or_place(monkeypatch):
    sessions = {"id": "sessions", "type": "text", "text": "List the sessions", "options": []}
    contact = dict(CONTACT)
    out = _apply(
        monkeypatch, [sessions, contact], "Lunch 13:00-14:00; Talk 15:00-16:00, use my number",
        ("start_time", "13:00", "13:00"), ("location", "Lunch", "Lunch"),
    )
    assert out["requirements"]["location"] is None and "start_time" not in out["candidates"]


def test_the_organizer_an_administrator_named_is_not_taken_as_the_host(monkeypatch):
    out = _apply(
        monkeypatch, [{"id": "location", "type": "text", "text": "Where?", "options": []}], "Pune, for organizer Acme",
        ("location", "Pune", "Pune"), ("host_name", "Acme", "for organizer Acme"),
    )
    assert out["requirements"]["host_name"] is None
