"""The agent API: sign-in, private threads, and plans built from what the platform says."""

import json

import pytest

from tests.api.harness import COMPLETE, Harness
from tests.fake_backend import CHARITY, CORPORATE, ORGANIZER_ID, OTHER_ID, SOCIAL


# ---------------------------------------------------------------- sign-in
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}, {"Authorization": "Bearer wrong"}])
def test_without_a_valid_sign_in_nothing_happens(api: Harness, headers: dict) -> None:
    for reply in (
        api.client.post("/api/agent/threads", json={"message": COMPLETE}, headers=headers),
        api.client.get("/api/agent/threads/abcdefgh", headers=headers),
        api.client.post("/api/agent/threads/abcdefgh/messages", json={"message": "x"}, headers=headers),
    ):
        assert reply.status_code == 401
    assert not api.threads.documents and not api.messages.documents


def test_check_in_staff_cannot_create_events(api: Harness) -> None:
    assert api.send(COMPLETE, "staff-token").status_code == 403


@pytest.mark.parametrize(("failure", "status"), [(403, 403), (429, 429), (503, 503)])
def test_a_backend_that_cannot_confirm_the_user_stops_the_request(api: Harness, failure: int, status: int) -> None:
    api.backend.failures["/api/users/profile"] = failure

    assert api.send(COMPLETE).status_code == status
    assert not api.threads.documents


# ---------------------------------------------------------------- an organizer
def test_a_complete_request_gives_a_plan_with_platform_ids_and_price(api: Harness) -> None:
    api.backend.gst = 12

    reply = api.send(COMPLETE)

    assert reply.status_code == 201
    body = reply.json()
    assert body["status"] == "plan_ready"
    plan = body["plan"]
    assert plan["category"] == {"name": "Corporate", "category_id": CORPORATE, "subcategory": "Conference", "subcategory_id": "661000000000000000000001", "status": "resolved"}
    assert plan["organizer"] == {"organizer_id": ORGANIZER_ID, "name": None}
    assert (plan["billing"]["gst_percent"], plan["billing"]["gst_source"], plan["billing"]["rate_source"]) == ("12", "backend", "platform_rate")
    assert plan["billing"]["total"] == "268.80"
    assert not any("could not be read" in a for a in plan["assumptions"])
    assert not any("not yet matched" in a for a in plan["assumptions"])


def test_the_category_and_its_kind_are_asked_from_the_list(api: Harness) -> None:
    first = api.send("Create a Hackathon called Code Night in Pune on 2031-03-02, hosted by Soil Trust, contact 9876543210").json()
    thread = first["thread_id"]
    second = api.send("Social", thread=thread).json()
    third = api.send("Meetup", thread=thread).json()

    assert first["status"] == "needs_input" and first["missing_fields"] == ["category"]
    assert "I could not match 'Hackathon'. Choose one of: Corporate, Social, Charity." in first["questions"]["category"]
    assert second["missing_fields"] == ["subcategory"] and "Wedding, Meetup" in second["reply"]
    assert third["status"] == "plan_ready"
    assert (third["plan"]["category"]["category_id"], third["plan"]["category"]["subcategory"]) == (SOCIAL, "Meetup")


def test_a_category_without_kinds_needs_no_second_question(api: Harness) -> None:
    first = api.send("Create an event called Food Drive in Pune on 2031-03-02, hosted by Soil Trust, contact 9876543210").json()
    second = api.send("Charity", thread=first["thread_id"]).json()

    assert first["missing_fields"] == ["category"]
    assert second["status"] == "plan_ready" and second["plan"]["category"]["category_id"] == CHARITY


def test_without_the_category_list_the_plan_says_it_is_unmatched(api: Harness) -> None:
    api.backend.failures["/api/v1/categories"] = 503

    plan = api.send(COMPLETE).json()["plan"]

    assert plan["category"]["status"] == "unresolved" and plan["category"]["category_id"] is None
    assert any("not yet matched" in a for a in plan["assumptions"])


def test_rsvp_switched_off_by_the_administrator_is_not_offered(api: Harness) -> None:
    api.backend.features = {"allowEventRSVP": False, "askFoodPreference": True}

    plan = api.send(COMPLETE + ", with RSVP").json()["plan"]

    assert plan["rsvp"] == {"enabled": False, "last_date": None}
    assert any("switched off by the administrator" in a for a in plan["assumptions"])


def test_an_organizer_cannot_create_for_someone_else(api: Harness) -> None:
    assert api.send(COMPLETE, organizer_id=OTHER_ID).status_code == 403
    plan = api.send(COMPLETE + ", for organizer Bimal Other").json()["plan"]
    assert plan["organizer"]["organizer_id"] == ORGANIZER_ID


# ---------------------------------------------------------------- an administrator
def test_an_administrator_is_asked_whose_event_it_is_first(api: Harness) -> None:
    api.backend.custom_rates[OTHER_ID] = 2
    first = api.send("Create a Conference called Soil Summit", "admin-token").json()
    thread = first["thread_id"]
    second = api.send("Bimal", "admin-token", thread).json()
    third = api.send("2 March 2031 in Pune, hosted by Soil Trust, contact 9876543210, 80 guests", "admin-token", thread).json()

    assert first["missing_fields"][0] == "organizer"
    assert "organizer" not in second["missing_fields"]
    assert third["status"] == "plan_ready"
    assert third["plan"]["organizer"] == {"organizer_id": OTHER_ID, "name": "Bimal Other"}
    assert (third["plan"]["billing"]["rate_per_invitee"], third["plan"]["billing"]["rate_source"]) == ("2", "organizer_rate")


def test_the_screen_can_pass_the_chosen_organizer(api: Harness) -> None:
    plan = api.send(COMPLETE, "admin-token", organizer_id=ORGANIZER_ID).json()["plan"]

    assert plan["organizer"] == {"organizer_id": ORGANIZER_ID, "name": "Soil Trust"}
    assert plan["billing"]["rate_source"] == "platform_rate"


@pytest.mark.parametrize(("who", "reason"), [("Nobody", "No active organizer matches"), ("example.test", "Several organizers match")])
def test_an_unclear_organizer_is_asked_again(api: Harness, who: str, reason: str) -> None:
    body = api.send(f"{COMPLETE}, for organizer {who}", "admin-token").json()

    assert body["missing_fields"] == ["organizer"]
    assert reason in body["reply"]


def test_an_unknown_organizer_id_is_refused_in_the_conversation(api: Harness) -> None:
    body = api.send(COMPLETE, "admin-token", organizer_id="650000000000000000000077").json()

    assert body["missing_fields"] == ["organizer"] and "could not find that organizer" in body["reply"]


# ---------------------------------------------------------------- threads
def test_a_thread_can_be_reopened_with_its_history(api: Harness) -> None:
    first = api.send("Host an AI Summit in Goa").json()

    view = api.read(first["thread_id"]).json()

    assert (view["status"], view["missing_fields"], view["questions"]) == ("needs_input", first["missing_fields"], first["questions"])
    assert [m["role"] for m in view["history"]] == ["user", "assistant"]


def test_a_thread_is_private_to_its_owner(api: Harness) -> None:
    thread = api.send("Host an AI Summit in Goa").json()["thread_id"]

    for token in ("other-token", "admin-token"):
        assert api.read(thread, token).status_code == 404
        assert api.send("2 March 2031", token, thread).status_code == 404
    assert len(api.messages.documents) == 2  # nothing was added


def test_unknown_and_malformed_threads(api: Harness) -> None:
    assert api.read("00000000-0000-0000-0000-000000000000").status_code == 404
    assert api.send("hello", thread="00000000-0000-0000-0000-000000000000").status_code == 404
    assert api.read("bad!id__").status_code == 422
    assert not api.threads.documents


@pytest.mark.parametrize("body", [{}, {"message": "   "}, {"message": "x" * 2001}, {"message": "hi", "user_id": "me"}, {"message": "hi", "organizer_id": "abc"}])
def test_bad_requests(api: Harness, body: dict) -> None:
    assert api.client.post("/api/agent/threads", json=body, headers={"Authorization": "Bearer organizer-token"}).status_code == 422


def test_a_second_message_while_one_is_running_is_refused(api: Harness) -> None:
    thread = api.send("Host an AI Summit in Goa").json()["thread_id"]
    api.service.run_repository.acquire_thread_lock(thread, "another-run")

    assert api.send("2 March 2031", thread=thread).status_code == 409


def test_other_requests_get_a_plain_answer(api: Harness) -> None:
    body = api.send("What can you do?").json()

    assert body["status"] == "general_query_handled" and "create a new event" in body["reply"]
    assert body["plan"] is None


def test_the_token_is_not_stored_anywhere(api: Harness) -> None:
    first = api.send("Host an AI Summit in Goa").json()
    api.send("2 March 2031, hosted by Soil Trust, contact 9876543210", thread=first["thread_id"])

    stored = json.dumps([api.threads.documents, api.messages.documents, api.runs.documents, api.locks.documents], default=str)
    checkpoints = str(dict(api.checkpoints.storage)) + str(dict(api.checkpoints.writes)) + str(dict(api.checkpoints.blobs))
    assert "organizer-token" not in stored + checkpoints


def test_the_agent_only_reads_from_the_backend(api: Harness) -> None:
    api.send(COMPLETE)

    assert api.backend.calls and all(call.startswith("GET ") for call in api.backend.calls)


def test_a_found_organizer_stays_found_through_later_questions(api: Harness) -> None:
    start = "Create a Hackathon called Code Night in Pune on 2031-03-02, hosted by Soil Trust, contact 9876543210, for organizer Asha"
    first = api.send(start, "admin-token").json()
    second = api.send("Social", "admin-token", first["thread_id"]).json()
    third = api.send("Meetup", "admin-token", first["thread_id"]).json()

    assert (first["missing_fields"], second["missing_fields"]) == (["category"], ["subcategory"])
    assert third["status"] == "plan_ready"
    assert third["plan"]["organizer"] == {"organizer_id": ORGANIZER_ID, "name": "Soil Trust"}


def test_the_administrator_can_change_the_organizer_while_answering(api: Harness) -> None:
    start = "Create a Hackathon called Code Night in Pune on 2031-03-02, hosted by Soil Trust, contact 9876543210, for organizer Asha"
    first = api.send(start, "admin-token").json()
    done = api.send("Charity, for organizer Bimal", "admin-token", first["thread_id"]).json()

    assert done["plan"]["organizer"] == {"organizer_id": OTHER_ID, "name": "Bimal Other"}


def test_an_option_written_with_its_parent_settles_an_ambiguous_kind(api: Harness) -> None:
    api.backend.categories = [*api.backend.categories, {"_id": "660000000000000000000007", "name": "Family", "isActive": True, "subcategories": [{"_id": "661000000000000000000007", "name": "Wedding", "isActive": True}]}]
    first = api.send("Create a Wedding called Asha and Ravi in Pune on 2031-03-02, hosted by Rao Family, contact 9876543210").json()
    done = api.send("Family > Wedding", thread=first["thread_id"]).json()

    assert "Social > Wedding, Family > Wedding" in first["reply"]
    assert done["status"] == "plan_ready"
    assert done["plan"]["category"]["name"] == "Family"


def test_a_turn_that_fails_halfway_loses_nothing(api: Harness) -> None:
    first = api.send("Create a Conference called Soil Summit in Pune on 2031-03-02").json()
    api.backend.failures["/api/v1/categories"] = 401  # the sign-in expires after it was checked
    failed = api.send("hosted by Soil Trust", thread=first["thread_id"])
    del api.backend.failures["/api/v1/categories"]
    again = api.send("hosted by Soil Trust, contact 9876543210", thread=first["thread_id"]).json()

    assert failed.status_code == 401
    assert again["status"] == "plan_ready", again
    assert (again["plan"]["title"], again["plan"]["host"]["name"]) == ("Soil Summit", "Soil Trust")
