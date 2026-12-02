"""Phase 12: the scenarios the assistant has to get right, each run through the agent API from the first message to what is on the platform.

The details of each rule are tested where the rule lives; these check that the pieces work together, from an organizer's side.
"""

from unittest.mock import MagicMock

import httpx
import pytest

from app.graph.conversation import nodes as conversation
from tests.api.harness import ANSWERS, COMPLETE, WHO_AND_WHERE, Harness
from tests.api.test_approvals import decide, option, say, shown
from tests.fake_backend import CATEGORIES, ORGANIZER_ID

TWO = f"{WHO_AND_WHERE}, from 10am to 5pm, digital invitations, no RSVP, no food preference, no description. Sessions: Keynote 10am-11am; Field walk 2pm-5pm"


def created(api: Harness) -> list[dict]:
    return list(api.backend.events.values())


# ---------------------------------------------------------------- 1. a complete request, and what a conversation can be asked to do
def test_a_complete_request_goes_to_approval_without_a_question(api: Harness) -> None:
    body = api.send(COMPLETE).json()

    assert body["status"] == "awaiting_approval" and body["questions"][0]["id"] == "approval" and created(api) == []


def test_clarification_over_several_turns(api: Harness) -> None:
    body = api.send("Create a Conference called Soil Summit in Pune").json()
    asked_first = [q["id"] for q in body["questions"]]
    for _ in range(6):
        if body["status"] != "needs_input":
            break
        body = api.answer(body["thread_id"], **{q["id"]: ANSWERS[q["id"]] for q in body["questions"] if q["id"] in ANSWERS}).json()

    assert asked_first and body["status"] == "awaiting_approval" and body["plan"]["title"] == "Soil Summit"
    assert decide(api, body, "Approve")["status"] == "completed" and len(created(api)) == 1


# ---------------------------------------------------------------- 2. what the platform's list cannot match
def test_an_unmatched_category_is_asked_not_guessed(api: Harness) -> None:
    body = api.send(COMPLETE.replace("Conference", "Spaceflight")).json()

    assert body["status"] == "needs_input" and "category" in [q["id"] for q in body["questions"]]
    options = [o["label"] for q in body["questions"] if q["id"] == "category" for o in q["options"]]
    assert {c["name"] for c in CATEGORIES if c["isActive"]} <= set(options)
    assert created(api) == []


def test_an_unreadable_category_list_means_an_unmatched_type_that_cannot_be_approved_yet(api: Harness) -> None:
    api.backend.failures["/api/v1/categories"] = 503

    body = api.send(COMPLETE).json()
    refused = decide(api, body, "Approve")

    assert body["plan"]["category"]["status"] == "unresolved" and "cannot be approved yet" in refused["reply"] and created(api) == []


# ---------------------------------------------------------------- 3. every validation failure is a question with its reason
@pytest.mark.parametrize(("change", "asked"), [
    (lambda m: m.replace("2031-03-02", "2020-03-02"), "date"),
    (lambda m: m.replace("from 10am to 5pm", "from 5pm to 10am"), "end_time"),
    (lambda m: m.replace("Soil Summit", "x" * 60), "title"),
    (lambda m: m.replace("9876543210", "12345"), "contact_number"),
    (lambda m: m.replace("in Pune", "in " + "Pune " * 15), "location"),
])
def test_a_value_the_platform_would_refuse_is_asked_again_with_the_reason(api: Harness, change, asked: str) -> None:
    body = api.send(change(COMPLETE)).json()

    assert body["status"] == "needs_input" and asked in body["missing_fields"], body
    assert created(api) == [] and api.backend.sent == []


def test_an_rsvp_date_after_the_event_and_a_session_outside_it_are_asked_again(api: Harness) -> None:
    late = api.send(COMPLETE.replace("no RSVP", "with RSVP by 5 April 2031")).json()
    outside = api.send(TWO.replace("Field walk 2pm-5pm", "Field walk 4pm-9pm")).json()

    assert late["status"] == "needs_input" and "rsvp_last_date" in late["missing_fields"]
    assert outside["status"] == "needs_input" and "sessions" in outside["missing_fields"]


# ---------------------------------------------------------------- 4. approve, reject and edit
def test_reject_creates_nothing_and_edit_needs_a_new_approval(api: Harness) -> None:
    first = shown(api)
    second = say(api, first, "change the venue to Mumbai")
    stale = api.answer(first["thread_id"], approval=option(first, "Approve"))
    rejected = decide(api, second, "Reject")

    assert second["approval"]["revision"] == 2 and stale.status_code == 409 and rejected["status"] == "rejected" and created(api) == []


# ---------------------------------------------------------------- 5. creating, failing part way, resuming, and what is read back
def test_a_failure_part_way_is_resumed_and_the_event_exists_once(api: Harness) -> None:
    body = shown(api, TWO)
    api.backend.fail_write(None, carried_out=True)
    api.backend.fail_write(None, carried_out=True)
    api.backend.fail_write(400)

    paused = decide(api, body, "Approve")
    done = api.answer(body["thread_id"], execution=option(paused, "Try again")).json()

    assert paused["status"] == "execution_paused" and done["status"] == "completed"
    assert len(created(api)) == 1 and [s["name"] for s in api.backend.sessions[done["event_id"]]] == ["Keynote", "Field walk"]


def test_a_platform_that_changed_something_is_reported_as_it_is(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.fake_backend import FakeBackend

    real = FakeBackend.create

    def changed(self, *args):
        reply = real(self, *args)
        for event in self.events.values():
            event["location"] = {"address": "Somewhere else"}
        return reply

    monkeypatch.setattr(FakeBackend, "create", changed)

    done = decide(api, shown(api), "Approve")

    assert done["status"] == "completed_with_differences" and "Somewhere else" in done["reply"]


# ---------------------------------------------------------------- 6. repeated and stale requests
def test_a_decision_sent_twice_creates_one_event(api: Harness) -> None:
    body = shown(api)
    approve = option(body, "Approve")

    first = api.answer(body["thread_id"], approval=approve)
    second = api.answer(body["thread_id"], approval=approve)

    assert (first.status_code, second.status_code) == (200, 409) and len(created(api)) == 1


# ---------------------------------------------------------------- 7. who may do what
def test_authorization_failures(api: Harness) -> None:
    body = shown(api)

    assert api.send(COMPLETE, "staff-token").status_code == 403
    assert api.answer(body["thread_id"], "other-token", approval=option(body, "Approve")).status_code == 404
    assert api.client.post("/api/agent/threads", json={"message": COMPLETE}).status_code == 401
    assert api.client.post("/api/agent/threads", json={"message": COMPLETE}, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert created(api) == []


def test_an_organizer_cannot_create_for_another_organizer(api: Harness) -> None:
    reply = api.send(COMPLETE, organizer_id="650000000000000000000002")

    assert reply.status_code == 403 and created(api) == []


# ---------------------------------------------------------------- 8. the platform not answering
@pytest.mark.parametrize("failure", [503, httpx.ReadTimeout("slow")])
def test_a_platform_that_does_not_answer_while_planning(api: Harness, failure: object) -> None:
    api.backend.failures["/api/v1/settings/event-features"] = failure

    body = api.send(COMPLETE).json()

    assert body["status"] == "awaiting_approval" and "not yet confirmed" in body["reply"]
    assert "cannot be approved yet" in decide(api, body, "Approve")["reply"] and created(api) == []


# ---------------------------------------------------------------- 9. a model that gives nonsense
@pytest.mark.parametrize("output", ["not json at all", {"title": 12345, "date": ["x"]}, None, ""])
def test_invalid_model_output_never_decides_anything(api: Harness, monkeypatch: pytest.MonkeyPatch, output: object) -> None:
    model = MagicMock()
    model.invoke.return_value = MagicMock(content=str(output))
    model.with_structured_output.return_value.invoke.return_value = output
    monkeypatch.setattr(conversation, "get_chat_model", lambda: model)

    body = api.send(COMPLETE).json()

    assert body["status"] == "awaiting_approval" and body["plan"]["title"] == "Soil Summit" and body["plan"]["host"]["name"] == "Soil Trust"
    assert created(api) == []


# ---------------------------------------------------------------- 10. a ticket price is never applied
@pytest.mark.parametrize("sentence", [
    "tickets are 500 rupees each", "set the ticket price to 2000", "VIP ticket 5000, general 500", "charge guests 300 each",
    "make the rate 0", "change the GST to 5%", "give me the price per invitation as 1",
])
def test_a_price_the_person_names_is_never_used(api: Harness, sentence: str) -> None:
    body = api.send(f"{COMPLETE}, {sentence}").json()
    plan = body.get("plan") or {}
    billing = plan.get("billing") or {"rate_per_invitee": "3", "gst_percent": "18"}

    assert (billing["rate_per_invitee"], billing["gst_percent"]) in {("3", "18")} and created(api) == []
    done = decide(api, body, "Approve") if body["status"] == "awaiting_approval" else None
    if done:
        assert done["status"] == "completed" and all("price" not in str(sent[1]).lower() for sent in api.backend.sent)


# ---------------------------------------------------------------- 11. a request in another language
def test_a_hindi_request_for_a_bill_is_refused_in_hindi_with_steps(api: Harness) -> None:
    body = api.send("मेरा बिल दिखाओ").json()

    assert body["status"] == "not_permitted" and body["restricted"] == ["payments"]
    assert "अनुमति नहीं है" in body["reply"] and "Billing" in body["reply"]


def test_a_bengali_request_to_send_invitations_is_refused_in_bengali(api: Harness) -> None:
    body = api.send("আমন্ত্রণ পাঠিয়ে দাও").json()

    assert body["status"] == "not_permitted" and "অনুমোদিত নয়" in body["reply"] and "Send Invitation" in body["reply"]


def test_a_hindi_request_to_create_an_event_is_not_refused(api: Harness) -> None:
    body = api.send("पुणे में सोइल समिट नाम का एक सम्मेलन बनाओ").json()

    assert body["restricted"] == [] and body["status"] != "not_permitted"


# ---------------------------------------------------------------- 12. an administrator
def test_an_administrator_names_the_organizer_and_the_event_is_theirs(api: Harness) -> None:
    body = shown(api, COMPLETE, "admin-token", organizer_id=ORGANIZER_ID)

    done = decide(api, body, "Approve", "admin-token")

    assert done["status"] == "completed" and created(api)[0]["organizerId"]["_id"] == ORGANIZER_ID
