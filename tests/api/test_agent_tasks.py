"""Tasks on existing events through the API: asked for, shown, and done only after a Yes."""

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.graph.manage.understand import understand
from tests.api.harness import COMPLETE, Harness
from tests.fake_backend import ADMIN_ID, ORGANIZER_ID

SUMMIT, GALA = "670000000000000000000a01", "670000000000000000000a02"


def event(event_id: str, title: str, owner: str = ORGANIZER_ID, **extra: Any) -> dict[str, Any]:
    return {
        "_id": event_id, "title": title, "status": "PUBLISHED", "organizerId": {"_id": owner}, "location": {"address": "Pune"},
        "hostName": "Soil Trust", "contactNumber": "9876543210", "updatedAt": "2030-01-01T00:00:00.000Z",
        "schedule": {"start": "2031-03-02T04:30:00.000Z", "end": "2031-03-02T11:30:00.000Z"}, **extra,
    }


@pytest.fixture
def tasks(api: Harness) -> Harness:
    api.backend.events[SUMMIT] = event(SUMMIT, "Soil Summit")
    api.backend.events[GALA] = event(GALA, "Winter Gala")
    api.backend.accepts_writes = True
    return api


def pick(reply: dict, label: str) -> dict[str, str]:
    question = reply["questions"][0]
    return {question["id"]: next(o["value"] for o in question["options"] if o["label"].startswith(label))}


def yes(api: Harness, reply: dict, token: str = "organizer-token") -> dict:
    return api.answer(reply["thread_id"], token, **pick(reply, "Yes")).json()


def changes(api: Harness) -> list[tuple[str, str, dict | None]]:
    return api.backend.changed


def test_a_rename_is_shown_and_saved_only_after_yes(tasks: Harness, offline_model: MagicMock) -> None:
    asked = tasks.send("change the name from soil summit to Agentic Test Run1").json()

    assert asked["status"] == "needs_input" and "Name: Soil Summit → Agentic Test Run1" in asked["reply"]
    assert changes(tasks) == []
    offline_model.with_structured_output.assert_not_called()

    done = yes(tasks, asked)

    assert done["status"] == "task_done" and 'Done. "Agentic Test Run1" is updated.' in done["reply"], done
    assert changes(tasks) == [("PATCH", f"/api/v1/events/{SUMMIT}", {"title": "Agentic Test Run1"})]
    assert tasks.backend.headers[-1]["if-match"] == "2030-01-01T00:00:00.000Z"
    assert tasks.read(asked["thread_id"]).json()["status"] == "task_done"


def test_no_changes_nothing(tasks: Harness) -> None:
    asked = tasks.send("change the venue of Soil Summit to Town Hall").json()

    done = tasks.answer(asked["thread_id"], **pick(asked, "No")).json()

    assert done["status"] == "task_done" and "Nothing was changed." in done["reply"] and changes(tasks) == []


@pytest.mark.parametrize("reply", ["maybe", "go on then", "do:00000000-0000-0000-0000-000000000000"])
def test_only_the_yes_of_this_confirmation_counts(tasks: Harness, reply: str) -> None:
    asked = tasks.send("change the venue of Soil Summit to Town Hall").json()

    after = tasks.send(reply, thread=asked["thread_id"]).json()

    assert after["status"] == "needs_input" and changes(tasks) == []


def test_the_event_and_the_detail_are_asked_when_not_said(tasks: Harness) -> None:
    which = tasks.send("update my event").json()
    assert which["questions"][0]["id"] == "task_event" and changes(tasks) == []

    what = tasks.answer(which["thread_id"], **pick(which, "Winter Gala")).json()
    value = tasks.answer(what["thread_id"], task_field="host_name").json()
    asked = tasks.answer(value["thread_id"], new_host_name="Asha Roy").json()

    assert 'Change "Winter Gala"' in asked["reply"] and "Host: Soil Trust → Asha Roy" in asked["reply"]


def test_a_follow_up_means_the_event_just_created(api: Harness) -> None:
    plan = api.send(COMPLETE).json()
    created = api.answer(plan["thread_id"], **pick(plan, "Approve")).json()
    assert created["status"] == "completed"
    api.backend.accepts_writes = True

    asked = api.send("rename it to Agentic Test Run1", thread=plan["thread_id"]).json()
    done = yes(api, asked)

    assert done["status"] == "task_done", done
    assert changes(api)[0][1] == f"/api/v1/events/{created['event_id']}"


def test_moving_the_date_takes_the_session_with_it(tasks: Harness) -> None:
    tasks.backend.add_session(SUMMIT, "Main", "2031-03-02T04:30:00.000Z", "2031-03-02T11:30:00.000Z")

    asked = tasks.send("move Soil Summit event to 12 June 2031").json()
    yes(tasks, asked)

    moved = {"start": "2031-06-12T04:30:00.000Z", "end": "2031-06-12T11:30:00.000Z"}
    assert "Sessions move with it" in asked["reply"]
    assert [c[2] for c in changes(tasks)] == [{"schedule": moved}, {"schedule": moved}]


def test_the_platforms_refusal_is_passed_on(tasks: Harness) -> None:
    asked = tasks.send("change the venue of Soil Summit to Town Hall").json()
    tasks.backend.fail_change(409, "EVENT_LOCKED", "This event can't be edited after invitations have been sent.")

    done = yes(tasks, asked)

    assert done["status"] == "task_done" and "Nothing was changed. This event can't be edited" in done["reply"]


def test_deleting_needs_the_events_name_typed(tasks: Harness) -> None:
    tasks.backend.events[GALA]["status"] = "CANCELLED"
    asked = tasks.send("delete the Winter Gala event").json()

    wrong = tasks.send("yes", thread=asked["thread_id"]).json()
    assert wrong["status"] == "needs_input" and changes(tasks) == []

    done = tasks.send("Winter Gala", thread=asked["thread_id"]).json()
    assert done["status"] == "task_done", done
    assert changes(tasks) == [("POST", f"/api/v1/events/{GALA}/delete", {"confirmTitle": "Winter Gala"})]


def test_an_upcoming_event_is_cancelled_before_it_can_be_deleted(tasks: Harness) -> None:
    refused = tasks.send("delete the Winter Gala event").json()
    assert refused["status"] == "task_done" and "cancel it first" in refused["reply"]

    asked = tasks.send("cancel the Winter Gala event", thread=refused["thread_id"]).json()
    yes(tasks, asked)

    assert changes(tasks) == [("POST", f"/api/v1/events/{GALA}/cancel", {})]


def test_a_guest_is_added_without_the_model_seeing_them(tasks: Harness, offline_model: MagicMock) -> None:
    first = tasks.send("add guest Ravi Kumar to Soil Summit, ravi@example.com for 2 people").json()
    assert [q["id"] for q in first["questions"]] == ["person_phone"]

    asked = tasks.answer(first["thread_id"], person_phone="SKIP").json()
    done = yes(tasks, asked)

    assert done["status"] == "task_done"
    assert changes(tasks) == [("POST", f"/api/v1/events/{SUMMIT}/invitees", {"name": "Ravi Kumar", "guestCount": 2, "email": "ravi@example.com"})]
    offline_model.with_structured_output.assert_not_called()


def test_a_guest_needs_an_email_or_a_mobile(tasks: Harness) -> None:
    first = tasks.send("add a guest to Soil Summit").json()

    again = tasks.answer(first["thread_id"], person_name="Ravi", person_email="SKIP", person_phone="SKIP", guest_count="1").json()

    assert "needs an e-mail address or a mobile number" in again["reply"] and changes(tasks) == []


def test_a_print_only_event_takes_a_guest_with_no_contact(tasks: Harness) -> None:
    tasks.backend.events[SUMMIT]["invitationType"] = "PRINT"
    first = tasks.send("add a guest to Soil Summit").json()

    asked = tasks.answer(first["thread_id"], person_name="Ravi", person_email="SKIP", person_phone="SKIP", guest_count="1").json()
    yes(tasks, asked)

    assert changes(tasks) == [("POST", f"/api/v1/events/{SUMMIT}/invitees", {"name": "Ravi", "guestCount": 1})]


def test_the_guest_to_remove_is_chosen_when_two_match(tasks: Harness) -> None:
    tasks.backend.guests[SUMMIT] = [
        {"_id": "690000000000000000000001", "name": "Ravi Kumar", "email": "ravi@example.com"},
        {"_id": "690000000000000000000002", "name": "Ravi Das", "mobile": "9000000001"},
    ]
    which = tasks.send("remove guest Ravi from Soil Summit").json()
    assert which["questions"][0]["id"] == "guest_pick" and "ravi@example.com" not in which["reply"]

    asked = tasks.answer(which["thread_id"], **pick(which, "Ravi Das")).json()
    yes(tasks, asked)

    assert changes(tasks) == [("DELETE", "/api/v1/invitees/690000000000000000000002", None)]


def test_a_system_user_is_added_without_a_password(tasks: Harness) -> None:
    first = tasks.send("add a system user Meena Das, meena@example.com").json()
    asked = tasks.answer(first["thread_id"], person_phone="9876500000").json()
    yes(tasks, asked)

    assert changes(tasks) == [("POST", "/api/users", {"fullName": "Meena Das", "email": "meena@example.com", "role": "SYSTEM_USER", "phone": "9876500000"})]


def test_staff_are_assigned_and_removed(tasks: Harness) -> None:
    asked = tasks.send("assign Dev to the Soil Summit event").json()
    yes(tasks, asked)
    removed = tasks.send("unassign Dev from Soil Summit", thread=asked["thread_id"]).json()
    yes(tasks, removed)

    assert [c[:2] for c in changes(tasks)] == [("POST", f"/api/v1/events/{SUMMIT}/assignments"), ("DELETE", "/api/v1/assignments/6a0000000000000000000001")]


def test_an_administrator_is_asked_which_organizer_the_staff_are_for(tasks: Harness) -> None:
    first = tasks.send("add a system user Meena Das, meena@example.com", "admin-token").json()

    assert first["questions"][0]["id"] == "task_organizer" and ADMIN_ID != ORGANIZER_ID


def test_another_organizers_event_cannot_be_touched(tasks: Harness) -> None:
    reply = tasks.send("change the venue of Soil Summit event to Town Hall", "other-token").json()

    assert reply["status"] == "task_done" and "no events yet" in reply["reply"] and changes(tasks) == []


@pytest.mark.parametrize("text", ["pay my pending bill", "change my password"])
def test_sensitive_requests_are_still_refused_during_a_task(tasks: Harness, text: str) -> None:
    first = tasks.send("add a guest to Soil Summit").json()

    after = tasks.send(text, thread=first["thread_id"]).json()

    assert after["status"] == "needs_input" and "I am not permitted" in after["reply"] and changes(tasks) == []


def test_stop_ends_a_task(tasks: Harness) -> None:
    first = tasks.send("add a guest to Soil Summit").json()

    done = tasks.send("never mind", thread=first["thread_id"]).json()

    assert done["status"] == "task_done" and changes(tasks) == []
    assert "Nothing was changed." in json.dumps(done)


@pytest.mark.parametrize("text", [
    "A conference on climate change in Pune, venue Town Hall", "I want a summit about how we move to clean energy on 5 May 2031",
])
def test_words_inside_a_description_are_not_a_task(text: str) -> None:
    assert understand(text) is None


@pytest.mark.parametrize(("text", "action"), [
    ("Can we reschedule the event date?", "edit_event"), ("please cancel my meetup", "cancel_event"),
    ("I want to delete the Soil Summit event", "delete_event"), ("cancel it", "cancel_event"),
])
def test_requests_for_a_task_are_recognised(text: str, action: str) -> None:
    assert understand(text)["action"] == action


def test_a_new_name_is_taken_as_written(tasks: Harness) -> None:
    first = tasks.send("update my event").json()
    what = tasks.answer(first["thread_id"], **pick(first, "Soil Summit")).json()
    tasks.answer(what["thread_id"], task_field="title")

    asked = tasks.send("Cancel Culture Summit", thread=first["thread_id"]).json()

    assert "Name: Soil Summit → Cancel Culture Summit" in asked["reply"]
