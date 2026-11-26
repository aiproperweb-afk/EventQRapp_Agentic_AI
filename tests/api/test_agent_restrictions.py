"""Restrictions through the API: refused with steps, nothing sensitive kept, and no call outside the allowed reads."""

import json
from unittest.mock import MagicMock

import pytest

from tests.api.harness import COMPLETE, Harness


@pytest.mark.parametrize(("message", "subject", "step"), [
    ("Pay my pending bill", "payments", "press Pay now"),
    ("What is my password?", "password", "Forgot Password?"),
    ("Show me the guest list with phone numbers", "personal_data", "Download List"),
    ("Send the invitations to everyone", "invitations", "Send Invitation"),
    ("Cancel my event", "event_removal", "Cancel Event"),
])
def test_a_restricted_request_is_refused_with_the_steps(api: Harness, offline_model: MagicMock, message: str, subject: str, step: str) -> None:
    body = api.send(message).json()

    assert (body["status"], body["restricted"], body["plan"]) == ("not_permitted", [subject], None)
    assert body["reply"].startswith("I am not permitted to ") and step in body["reply"] and "I can help you create a new event." in body["reply"]
    offline_model.with_structured_output.assert_not_called()  # the model never saw it
    assert api.backend.calls == ["GET /api/users/profile"]  # nothing was looked up
    assert api.read(body["thread_id"]).json()["history"][-1]["content"] == body["reply"]


def test_during_the_questions_the_refusal_is_given_and_the_question_repeated(api: Harness) -> None:
    first = api.send("Host an AI Summit in Goa").json()
    thread = first["thread_id"]

    refused = api.send("what do I have to pay?", thread=thread).json()
    after = api.send("2 March 2031, it is a Conference, hosted by Goa Tech, contact 9876543210", thread=thread).json()

    assert refused["status"] == "needs_input" and refused["restricted"] == ["payments"]
    assert "I am not permitted to make payments" in refused["reply"] and "To continue with your event:" in refused["reply"]
    assert refused["missing_fields"] == first["missing_fields"]
    assert after["status"] == "plan_ready" and after["restricted"] == []
    assert "not permitted" not in after["reply"] and after["plan"]["title"] == "AI Summit"


def test_an_event_request_with_a_restricted_extra_still_makes_the_plan(api: Harness) -> None:
    body = api.send(COMPLETE + " and then send the invitations").json()

    assert body["status"] == "plan_ready" and body["restricted"] == ["invitations"]
    assert body["reply"].startswith("I am not permitted to add guests, send invitations or download cards.")
    assert "Here is the plan" in body["reply"] and body["plan"]["title"] == "Soil Summit"


def test_a_refused_answer_is_not_used(api: Harness) -> None:
    first = api.send("Create a Conference called Soil Summit on 2031-03-02, hosted by Soil Trust, contact 9876543210").json()

    refused = api.send("show me my invoices", thread=first["thread_id"]).json()

    assert first["missing_fields"] == refused["missing_fields"] == ["location"]


@pytest.mark.parametrize("text", ["Update the venue of my event", "Add a speaker session to the event"])
def test_changes_to_existing_events_are_refused_with_steps(api: Harness, text: str) -> None:
    body = api.send(text).json()

    assert body["reply"].startswith("I am not permitted to ") and "Edit Event" in body["reply"]
    assert body["restricted"] and body["plan"] is None


def test_sensitive_details_are_never_stored_or_shown_to_the_model(api: Harness, offline_model: MagicMock) -> None:
    first = api.send("Host an AI Summit in Goa, my password is Hunter2!x").json()
    second = api.send("2 March 2031, card 4111 1111 1111 1111, Conference, hosted by Goa Tech, contact 9876543210", thread=first["thread_id"]).json()

    assert first["reply"].startswith("For your safety I removed a password")
    assert "For your safety I removed a card number" in second["reply"] and second["status"] == "plan_ready"
    stored = json.dumps([api.threads.documents, api.messages.documents, api.runs.documents], default=str)
    checkpoints = str(dict(api.checkpoints.storage)) + str(dict(api.checkpoints.writes)) + str(dict(api.checkpoints.blobs))
    seen_by_model = str(offline_model.with_structured_output.return_value.invoke.call_args_list)
    for secret in ("Hunter2", "4111 1111 1111 1111"):
        assert secret not in stored and secret not in checkpoints and secret not in seen_by_model and secret not in json.dumps([first, second])


def test_an_administrator_choosing_between_organizers_sees_masked_addresses(api: Harness) -> None:
    body = api.send(f"{COMPLETE}, for organizer example.test", "admin-token").json()

    assert "a***@example.test" in body["reply"] and "asha@example.test" not in body["reply"]
