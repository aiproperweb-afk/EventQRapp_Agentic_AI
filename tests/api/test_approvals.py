"""Phase 8, through the agent API: one explicit decision on one exact plan version, kept, resumable, and checked again before writes."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.graph.conversation import nodes as conversation
from app.graph.review import nodes as review
from app.graph.review.approvals import (
    ApprovalRequiredError,
    plan_digest,
    require_approval,
)
from app.services.platform import BackendPlatform, Platform
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.user import get_current_user
from tests.api.harness import COMPLETE, WHO_AND_WHERE, Harness
from tests.fake_backend import CATEGORIES, ORGANIZER_ID, OTHER_ID

NOW = datetime(2030, 6, 1, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def ids(body: dict) -> list[str]:
    return [q["id"] for q in body["questions"]]


def option(body: dict, label: str) -> str:
    return next(o["value"] for q in body["questions"] for o in q["options"] if o["label"] == label)


def shown(api: Harness, message: str = COMPLETE, token: str = "organizer-token", **body: str) -> dict:
    reply = api.send(message, token, **body).json()
    assert reply["status"] == "awaiting_approval", reply
    return reply


def decide(api: Harness, body: dict, label: str, token: str = "organizer-token") -> dict:
    reply = api.answer(body["thread_id"], token, approval=option(body, label))
    assert reply.status_code == 200, reply.text
    return reply.json()


def say(api: Harness, body: dict, message: str, token: str = "organizer-token") -> dict:
    reply = api.send(message, token, thread=body["thread_id"])
    assert reply.status_code == 200, reply.text
    return reply.json()


def post(api: Harness, approval_id: str, token: str = "organizer-token", **body: Any):
    return api.client.post(f"/api/agent/approvals/{approval_id}", json=body, headers={"Authorization": f"Bearer {token}"})


def records(api: Harness) -> list[dict]:
    return sorted(api.approvals.documents.values(), key=lambda r: r["revision"])


def statuses(api: Harness) -> list[str]:
    return [r["status"] for r in records(api)]


# ---------------------------------------------------------------- the plan is shown and asked about
def test_the_decision_is_a_question_about_a_recorded_version(api: Harness) -> None:
    body = shown(api, COMPLETE.replace("no RSVP", "with RSVP by 1 March 2031"))

    (question,) = body["questions"]
    assert (question["id"], question["type"], question["allow_custom"]) == ("approval", "choice", True)
    assert [o["label"] for o in question["options"]] == ["Approve", "Edit", "Reject"]
    approval = body["approval"]
    assert (approval["revision"], approval["status"]) == (1, "pending")
    assert all(o["value"].endswith(approval["approval_id"]) for o in question["options"])
    (record,) = records(api)
    assert (record["approval_id"], record["thread_id"], record["user_id"], record["status"]) == (
        approval["approval_id"], body["thread_id"], ORGANIZER_ID, "pending")
    assert record["snapshot"] == body["plan"] and record["digest"] == plan_digest(body["plan"])


def test_the_summary_says_what_approving_means(api: Harness) -> None:
    text = shown(api)["reply"]

    for words in (
        "version 1", "- Event name: Soil Summit (from you)", "- Type: Corporate > Conference (from you)", "- Time zone: Asia/Kolkata (set by the platform)",
        "- Sessions: Entry Session Sunday, 2 March 2031, 10:00 AM", "₹3 + 18% GST", "set by the administrator", "Creating the event is not charged",
        "Estimate for 80 guests, if all are charged: ₹240.00 + ₹43.20 GST = ₹283.20", "Notes:",
        "The event is live as soon as it is created. Guests receive nothing until you send invitations.", "Do you approve version 1",
    ):
        assert words in text, words
    assert text.count("live as soon as") == 1


def test_a_waiting_plan_can_be_read_again(api: Harness) -> None:
    body = shown(api)

    view = api.read(body["thread_id"]).json()

    assert view["status"] == "awaiting_approval"
    assert (view["questions"], view["plan"], view["approval"], view["reply"]) == (body["questions"], body["plan"], body["approval"], body["reply"])


# ---------------------------------------------------------------- approve and reject
def test_approving_records_exactly_that_version(api: Harness) -> None:
    body = shown(api)

    done = decide(api, body, "Approve")

    # the approval is recorded, and the approved plan is then carried out (test_execution checks that)
    assert done["status"] == "completed" and done["plan"] == body["plan"] and done["questions"] == []
    assert done["approval"] == {**body["approval"], "status": "approved"}
    (record,) = records(api)
    assert (record["status"], record["decider"]) == ("approved", ORGANIZER_ID) and record["decided_at"]
    assert api.read(body["thread_id"]).json()["status"] == "completed"
    assert api.read(body["thread_id"]).json()["history"][-2]["content"] == "Decision: Approve"


def test_rejecting_discards_the_plan_and_the_next_message_starts_again(api: Harness) -> None:
    body = shown(api)

    done = decide(api, body, "Reject")
    again = say(api, done, "Create a Wedding called Asha Day in Pune")

    assert done["status"] == "rejected" and done["plan"] is None and "nothing was created" in done["reply"]
    assert statuses(api) == ["rejected"]
    assert again["status"] == "needs_input" and "title" not in again["missing_fields"] and "date" in again["missing_fields"]


def test_a_second_plan_on_a_thread_is_a_new_version(api: Harness) -> None:
    first = decide(api, shown(api), "Reject")

    second = say(api, first, COMPLETE)

    assert second["approval"]["revision"] == 2 and second["approval"]["approval_id"] != first["approval"]["approval_id"]
    assert statuses(api) == ["rejected", "pending"]


@pytest.mark.parametrize("typed", [
    "approve", "Approve", "yes", "ok", "yes, approve it", "go ahead", "create it", "reject", "cancel", "cancel the event", "discard this plan", "no",
])
def test_typed_words_never_decide(api: Harness, typed: str) -> None:
    body = shown(api)

    for reply in (say(api, body, typed), api.answer(body["thread_id"], approval=typed).json()):
        assert reply["status"] == "awaiting_approval" and reply["approval"] == body["approval"], reply
        assert "choose that option" in reply["reply"] and "not permitted" not in reply["reply"]
    assert statuses(api) == ["pending"]


def test_a_message_sent_with_approve_decides_nothing(api: Harness) -> None:
    body = shown(api)

    reply = api.answer(body["thread_id"], message="but change the venue", approval=option(body, "Approve")).json()

    assert reply["status"] == "awaiting_approval" and "nothing was decided" in reply["reply"]
    assert statuses(api) == ["pending"]


# ---------------------------------------------------------------- stale, repeated and other people's decisions
def test_a_decision_for_an_earlier_version_is_refused(api: Harness) -> None:
    first = shown(api)
    second = say(api, first, "change the venue to Mumbai")

    for label in ("Approve", "Reject", "Edit"):
        late = api.answer(first["thread_id"], approval=option(first, label))
        assert late.status_code == 409 and "earlier version" in late.json()["detail"]
    assert post(api, first["approval"]["approval_id"], decision="approve").status_code == 409
    assert statuses(api) == ["superseded", "pending"]
    assert api.read(first["thread_id"]).json()["approval"] == second["approval"]


def test_a_repeated_decision_is_refused(api: Harness) -> None:
    body = shown(api)
    approve = option(body, "Approve")
    decide(api, body, "Approve")

    assert api.answer(body["thread_id"], approval=approve).status_code == 409
    assert post(api, body["approval"]["approval_id"], decision="approve").status_code == 409
    assert post(api, body["approval"]["approval_id"], decision="reject").status_code == 409
    assert statuses(api) == ["approved"]


def test_another_user_cannot_see_or_decide(api: Harness) -> None:
    body = shown(api)
    identifier = body["approval"]["approval_id"]

    assert api.client.get(f"/api/agent/approvals/{identifier}", headers={"Authorization": "Bearer other-token"}).status_code == 404
    assert post(api, identifier, "other-token", decision="approve").status_code == 404
    assert post(api, identifier, "admin-token", decision="approve").status_code == 404
    assert api.answer(body["thread_id"], "other-token", approval=option(body, "Approve")).status_code == 404
    assert post(api, identifier, "staff-token", decision="approve").status_code == 403
    assert api.client.post(f"/api/agent/approvals/{identifier}", json={"decision": "approve"}).status_code == 401
    assert statuses(api) == ["pending"]


# ---------------------------------------------------------------- the approvals route
@pytest.mark.parametrize(("decision", "status", "recorded"), [("approve", "completed", "approved"), ("reject", "rejected", "rejected")])
def test_the_route_decides_the_named_version(api: Harness, decision: str, status: str, recorded: str) -> None:
    body = shown(api)
    identifier = body["approval"]["approval_id"]

    reply = post(api, identifier, decision=decision)
    view = api.client.get(f"/api/agent/approvals/{identifier}", headers={"Authorization": "Bearer organizer-token"}).json()

    assert reply.status_code == 200 and reply.json()["status"] == status
    assert (view["status"], view["revision"], view["thread_id"], view["plan"]) == (recorded, 1, body["thread_id"], body["plan"])
    assert "user_id" not in view and "digest" not in view


def test_the_route_edits_with_or_without_the_change(api: Harness) -> None:
    body = shown(api)

    asked = post(api, body["approval"]["approval_id"], decision="edit").json()
    assert ids(asked) == ["edit_request"] and statuses(api) == ["pending"]
    assert post(api, body["approval"]["approval_id"], decision="approve").status_code == 409  # back to the plan first
    changed = post(api, body["approval"]["approval_id"], decision="edit", change="change the venue to Mumbai").json()
    direct = post(api, changed["approval"]["approval_id"], decision="edit", change="rename it to Soil Day").json()

    assert changed["plan"]["location"]["name"] == "Mumbai" and changed["approval"]["revision"] == 2
    assert (direct["plan"]["title"], direct["plan"]["location"]["name"], direct["approval"]["revision"]) == ("Soil Day", "Mumbai", 3)
    assert statuses(api) == ["superseded", "superseded", "pending"]


@pytest.mark.parametrize("body", [
    {}, {"decision": "publish"}, {"decision": "approve", "change": "x"}, {"decision": "reject", "change": "x"}, {"decision": "edit", "change": ""},
    {"decision": "approve", "plan": {}},
])
def test_the_route_takes_only_a_decision(api: Harness, body: dict) -> None:
    identifier = shown(api)["approval"]["approval_id"]

    assert post(api, identifier, **body).status_code == 422
    assert statuses(api) == ["pending"]


def test_an_unknown_approval_is_not_found(api: Harness) -> None:
    assert post(api, "00000000-0000-0000-0000-000000000000", decision="approve").status_code == 404
    assert post(api, "not-an-id", decision="approve").status_code == 422


# ---------------------------------------------------------------- edit: change, ask what is open, and approve again
def test_a_change_keeps_every_other_answer_and_needs_its_own_approval(api: Harness) -> None:
    first = shown(api)

    second = say(api, first, "change the venue to Mumbai")

    assert second["status"] == "awaiting_approval" and second["approval"]["revision"] == 2
    assert second["plan"]["location"] == {"name": "Mumbai"}
    assert {k: v for k, v in second["plan"].items() if k != "location"} == {k: v for k, v in first["plan"].items() if k != "location"}
    assert statuses(api) == ["superseded", "pending"]
    assert decide(api, second, "Approve")["plan"]["location"]["name"] == "Mumbai"


def test_edit_asks_which_detail_and_only_that_one(api: Harness) -> None:
    first = shown(api)

    which = decide(api, first, "Edit")
    assert ids(which) == ["edit_request"] and which["approval"] == first["approval"]
    assert {"title", "date", "session_choice", "description"} <= {o["value"] for o in which["questions"][0]["options"]}
    assert "organizer" not in [o["value"] for o in which["questions"][0]["options"]]
    asked = api.answer(first["thread_id"], edit_request="date").json()
    assert asked["status"] == "needs_input" and ids(asked) == ["date"] and "Date" not in asked["collected"]
    done = api.answer(first["thread_id"], date="9 March 2031").json()

    assert done["status"] == "awaiting_approval" and done["plan"]["schedule"]["start"].startswith("2031-03-09")
    assert done["approval"]["revision"] == 2


def test_going_back_shows_the_same_version(api: Harness) -> None:
    first = shown(api)
    which = decide(api, first, "Edit")

    back = api.answer(first["thread_id"], edit_request=option(which, "Nothing, show the plan again")).json()

    assert back["approval"] == first["approval"] and ids(back) == ["approval"] and statuses(api) == ["pending"]


def test_an_unreadable_change_asks_what_to_change(api: Harness) -> None:
    first = shown(api)

    asked = say(api, first, "make it better")
    done = say(api, asked, "change the venue to Mumbai")

    assert ids(asked) == ["edit_request"] and "could not tell what to change from 'make it better'" in asked["reply"]
    assert done["plan"]["location"]["name"] == "Mumbai" and statuses(api) == ["superseded", "pending"]


def test_a_change_to_what_the_plan_already_says_makes_no_new_version(api: Harness) -> None:
    first = shown(api)

    same = say(api, first, "change the venue to Pune")

    assert same["approval"] == first["approval"] and "already what the plan says" in same["reply"]


def test_the_part_that_could_not_be_read_is_said(api: Harness) -> None:
    done = say(api, shown(api), "change the venue to Mumbai and also make it fancier")

    assert done["plan"]["location"]["name"] == "Mumbai" and "did not change anything for 'make it fancier'" in done["reply"]


@pytest.mark.parametrize(("change", "asked", "answers"), [
    ("change the end time to 9am", "end_time", {"end_time": "18:00"}),
    ("change the date to 1 January 2020", "date", {"date": "2031-03-02"}),
    (f"rename it to {'x' * 60}", "title", {"title": "Soil Day"}),
    ("change the contact number to 123", "contact_number", {"contact_number": "9876500000"}),
    ("start at 6:00", "start_time", {"start_time": "06:00"}),
    ("change the type to Hackathon", "category", {"category": "Charity"}),
    ("3 sessions", "sessions", {"sessions": "A 10am-11am; B 11am-12pm; C 12pm-1pm"}),
    ("add RSVP", "rsvp_last_date", {"rsvp_last_date": "2031-03-01"}),
])
def test_what_a_change_leaves_open_or_breaks_is_asked(api: Harness, change: str, asked: str, answers: dict) -> None:
    first = shown(api)

    question = say(api, first, change)
    assert question["status"] == "needs_input" and asked in ids(question), question
    assert question["plan"] is None and question["approval"] is None
    done = api.finish(api.answer(first["thread_id"], **answers).json())

    assert done["status"] == "awaiting_approval", done
    assert done["approval"]["revision"] == 2 and statuses(api) == ["superseded", "pending"]


def test_a_date_change_asks_again_about_what_no_longer_fits(api: Harness) -> None:
    first = shown(api, COMPLETE.replace("no RSVP", "with RSVP by 1 March 2031"))

    question = say(api, first, "change the date to 20 February 2031")

    assert ids(question) == ["rsvp_last_date"] and "between today and the end" in question["questions"][0]["text"]


def test_print_to_digital_asks_the_questions_print_never_had(api: Harness) -> None:
    first = shown(api, f"{WHO_AND_WHERE}, from 10am to 5pm, printed cards only, one session, no description")

    question = say(api, first, "make it digital")

    assert ids(question) == ["rsvp", "food"]


def test_suggested_sessions_work_inside_an_edit(api: Harness) -> None:
    question = say(api, shown(api), "3 sessions")

    assert ids(question) == ["sessions"] and [o["value"] for o in question["questions"][0]["options"]] == ["SUGGEST"]


def test_a_new_event_typed_at_the_decision_is_not_read_as_a_change(api: Harness) -> None:
    first = shown(api)

    reply = say(api, first, "Create a Wedding called Asha Day in Delhi on 2031-05-04")

    assert reply["approval"] == first["approval"] and "choose Reject first" in reply["reply"]
    assert reply["plan"] == first["plan"]


@pytest.mark.parametrize(("message", "refused"), [
    ("send the invitations", "invitations"), ("change the price per guest to 1", "payments"), ("show me the guest list", "personal_data"),
    ("change my password", "password"),
])
def test_edits_are_screened_like_any_message(api: Harness, message: str, refused: str) -> None:
    first = shown(api)

    for reply in (say(api, first, message), api.answer(first["thread_id"], approval=message).json()):
        assert reply["restricted"] == [refused] and reply["reply"].startswith("I am not permitted")
        assert reply["approval"] == first["approval"] and reply["plan"] == first["plan"]


def test_the_allowed_part_of_a_mixed_request_is_applied(api: Harness) -> None:
    done = say(api, shown(api), "change the venue to Mumbai and then pay my bill")

    assert done["restricted"] == ["payments"] and done["reply"].startswith("I am not permitted")
    assert done["plan"]["location"]["name"] == "Mumbai" and done["approval"]["revision"] == 2


def test_a_refusal_stays_with_the_question_the_change_leads_to(api: Harness) -> None:
    question = say(api, shown(api), "change the end time to 9am and then pay my bill")

    assert question["status"] == "needs_input" and question["reply"].startswith("I am not permitted")


def test_sensitive_details_in_a_change_are_removed(api: Harness) -> None:
    first = shown(api)

    reply = say(api, first, "change the description to Pay with card 4111 1111 1111 1111")

    assert "4111" not in str(api.read(first["thread_id"]).json()) and "4111" not in str(api.approvals.documents)
    assert "removed a card number" in reply["reply"]


def test_a_thread_has_a_limited_number_of_versions(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(review, "MAX_REVISIONS", 2)
    second = say(api, shown(api), "change the venue to Mumbai")

    assert [o["label"] for o in second["questions"][0]["options"]] == ["Approve", "Reject"] and not second["questions"][0]["allow_custom"]
    again = say(api, second, "change the venue to Delhi")
    assert again["plan"]["location"]["name"] == "Mumbai" and "as often as one conversation allows" in again["reply"]
    assert decide(api, again, "Approve")["status"] == "completed"


def test_an_administrator_can_change_the_organizer(api: Harness) -> None:
    first = shown(api, COMPLETE, "admin-token", organizer_id=ORGANIZER_ID)

    which = decide(api, first, "Edit", "admin-token")
    assert "organizer" in [o["value"] for o in which["questions"][0]["options"]]
    asked = api.answer(first["thread_id"], "admin-token", edit_request="organizer").json()
    done = api.answer(first["thread_id"], "admin-token", organizer="bimal@example.test").json()

    assert ids(asked) == ["organizer"]
    assert done["plan"]["organizer"]["organizer_id"] == OTHER_ID and done["approval"]["revision"] == 2


def test_approval_with_a_different_organizer_is_refused(api: Harness) -> None:
    first = shown(api, COMPLETE, "admin-token", organizer_id=ORGANIZER_ID)

    reply = api.client.post(
        f"/api/agent/threads/{first['thread_id']}/messages", headers={"Authorization": "Bearer admin-token"},
        json={"answers": {"approval": option(first, "Approve")}, "organizer_id": OTHER_ID},
    ).json()

    assert reply["status"] == "awaiting_approval" and "different organizer" in reply["reply"] and statuses(api) == ["pending"]


# ---------------------------------------------------------------- approving checks the platform as it is now
def test_a_changed_price_needs_a_new_approval(api: Harness) -> None:
    first = shown(api)
    api.backend.platform_rate = 5

    second = decide(api, first, "Approve")

    assert second["status"] == "awaiting_approval" and second["approval"]["revision"] == 2
    assert second["plan"]["billing"]["rate_per_invitee"] == "5" and "differ from what you saw" in second["reply"]
    assert statuses(api) == ["superseded", "pending"]
    assert decide(api, second, "Approve")["status"] == "completed"


def test_a_switch_turned_off_needs_a_new_approval(api: Harness) -> None:
    first = shown(api, COMPLETE.replace("no RSVP", "with RSVP by 1 March 2031"))
    api.backend.features = {"allowEventRSVP": False, "askFoodPreference": True}

    second = decide(api, first, "Approve")

    assert second["plan"]["rsvp"] == {"enabled": False, "last_date": None} and second["approval"]["revision"] == 2
    assert statuses(api) == ["superseded", "pending"]


def test_a_type_switched_off_is_asked_again(api: Harness) -> None:
    first = shown(api)
    api.backend.categories = [c if c["name"] != "Corporate" else {**c, "isActive": False} for c in CATEGORIES]

    question = decide(api, first, "Approve")

    assert question["status"] == "needs_input" and ids(question) == ["category"], question
    assert statuses(api) == ["superseded"]
    done = api.answer(first["thread_id"], category="Charity").json()
    assert done["approval"]["revision"] == 2 and done["plan"]["category"]["name"] == "Charity"


def test_a_start_that_has_passed_is_asked_again(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    first = shown(api)
    later = datetime(2031, 3, 2, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    monkeypatch.setattr(review, "_now", lambda: later)

    question = decide(api, first, "Approve")

    assert question["status"] == "needs_input" and "start_time" in ids(question) and "passed" in question["reply"]
    assert statuses(api) == ["superseded"]


@pytest.mark.parametrize("path", ["/api/v1/categories", "/api/v1/settings/event-features"])
def test_a_plan_that_cannot_be_checked_is_not_approved(api: Harness, path: str) -> None:
    first = shown(api)
    api.backend.failures[path] = 503

    reply = decide(api, first, "Approve")

    assert reply["status"] == "awaiting_approval" and "cannot be approved yet" in reply["reply"] and statuses(api) == ["pending"]
    api.backend.failures.clear()
    assert decide(api, reply, "Approve")["status"] == "completed"


def test_an_unmatched_type_is_matched_before_it_can_be_approved(api: Harness) -> None:
    api.backend.failures["/api/v1/categories"] = 503
    first = shown(api)
    assert first["plan"]["category"]["status"] == "unresolved"
    api.backend.failures.clear()

    second = decide(api, first, "Approve")

    assert second["status"] == "awaiting_approval" and second["plan"]["category"]["status"] == "resolved", second
    assert second["approval"]["revision"] == 2 and statuses(api) == ["superseded", "pending"]


# ---------------------------------------------------------------- a turn that fails never decides later
def expire_during_approval(api: Harness) -> None:
    api.backend.failures["/api/v1/billing/rate"] = 401  # read while approving, after the sign-in was checked


def test_a_failed_approval_is_not_applied_to_the_next_message(api: Harness) -> None:
    first = shown(api)
    expire_during_approval(api)
    failed = api.answer(first["thread_id"], approval=option(first, "Approve"))
    api.backend.failures.clear()

    after = say(api, first, "change the venue to Mumbai")

    assert failed.status_code == 401
    assert after["status"] == "awaiting_approval" and after["plan"]["location"]["name"] == "Mumbai", after
    assert statuses(api) == ["superseded", "pending"]


def test_a_failed_approval_can_be_sent_again(api: Harness) -> None:
    first = shown(api)
    expire_during_approval(api)
    api.answer(first["thread_id"], approval=option(first, "Approve"))
    api.backend.failures.clear()
    assert api.read(first["thread_id"]).json()["approval"] == first["approval"] and statuses(api) == ["pending"]

    done = decide(api, first, "Approve")

    assert done["status"] == "completed" and statuses(api) == ["approved"]


def test_a_failed_approval_followed_by_other_words_decides_nothing(api: Harness) -> None:
    first = shown(api)
    expire_during_approval(api)
    api.answer(first["thread_id"], approval=option(first, "Approve"))
    api.backend.failures.clear()

    after = say(api, first, "wait")

    assert after["status"] == "awaiting_approval" and statuses(api) == ["pending"]


def test_a_failed_rejection_is_not_applied_to_an_approval(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    first = shown(api)
    real, calls = api.service.approvals.decide, []

    def database_fails_once(*args: Any):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the database went away")
        return real(*args)

    monkeypatch.setattr(api.service.approvals, "decide", database_fails_once)
    with pytest.raises(RuntimeError):
        api.answer(first["thread_id"], approval=option(first, "Reject"))

    done = decide(api, first, "Approve")

    assert done["status"] == "completed" and statuses(api) == ["approved"]


def test_a_decision_that_was_saved_is_reported_after_a_failure(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    first = shown(api)
    real = api.service.approvals.decide

    def saved_then_lost(*args: Any):
        real(*args)
        monkeypatch.setattr(api.service.approvals, "decide", real)
        raise RuntimeError("lost after saving")

    monkeypatch.setattr(api.service.approvals, "decide", saved_then_lost)
    with pytest.raises(RuntimeError):
        api.answer(first["thread_id"], approval=option(first, "Approve"))

    after = say(api, first, "change the venue to Mumbai")

    # the decision stands; the turn that made it failed, so nothing is created until the user asks again
    assert after["status"] == "execution_paused" and after["plan"] == first["plan"] and statuses(api) == ["approved"]
    assert api.backend.sent == []
    assert api.answer(first["thread_id"], execution=option(after, "Try again")).json()["status"] == "completed"


def test_a_change_that_stops_halfway_still_ends_in_a_new_version(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    first = shown(api)
    real, calls = conversation.match_platform_details, []

    def fails_once(*args: Any):
        calls.append(1)
        if len(calls) == 1:
            raise BackendError("UNAUTHORIZED", "expired")
        return real(*args)

    monkeypatch.setattr(conversation, "match_platform_details", fails_once)
    failed = api.send("change the venue to Mumbai", thread=first["thread_id"])
    after = say(api, first, "please carry on")

    assert failed.status_code == 401
    assert after["status"] == "awaiting_approval" and after["plan"]["location"]["name"] == "Mumbai", after
    assert after["approval"]["revision"] == 2 and statuses(api) == ["superseded", "pending"]


def test_a_failure_before_the_question_opens_one_record(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    real = review.render_summary

    def fails_once(*args: Any):
        monkeypatch.setattr(review, "render_summary", real)
        raise RuntimeError("stopped after the record was opened")

    monkeypatch.setattr(review, "render_summary", fails_once)
    first = api.send(COMPLETE.replace("no description", "")).json()
    with pytest.raises(RuntimeError):
        api.answer(first["thread_id"], description="NONE")

    after = say(api, first, "please carry on")

    assert after["status"] == "awaiting_approval" and statuses(api).count("pending") == 1 and len(records(api)) <= 2


# ---------------------------------------------------------------- the check write tools must call
def signed_in(api: Harness, token: str = "organizer-token") -> Platform:
    client = BackendClient(token, transport=api.backend.transport)
    return BackendPlatform(client, get_current_user(client))


def check(api: Harness, body: dict, **change: Any) -> dict:
    wanted = {
        "approval_id": body["approval"]["approval_id"], "thread_id": body["thread_id"], "user_id": ORGANIZER_ID,
        "platform": signed_in(api), "now": NOW, **change,
    }
    return require_approval(api.service.approvals, **wanted)


def approved(api: Harness, message: str = COMPLETE) -> dict:
    body = shown(api, message)
    assert decide(api, body, "Approve")["status"] == "completed"
    return body


def test_an_approved_plan_is_handed_to_the_writer(api: Harness) -> None:
    body = approved(api)

    assert check(api, body) == body["plan"]


@pytest.mark.parametrize("label", [None, "Reject"])
def test_an_undecided_or_rejected_plan_is_refused(api: Harness, label: str | None) -> None:
    body = shown(api)
    if label:
        decide(api, body, label)

    with pytest.raises(ApprovalRequiredError, match="not been approved"):
        check(api, body)


def test_a_replaced_version_is_refused(api: Harness) -> None:
    first = shown(api)
    say(api, first, "change the venue to Mumbai")

    with pytest.raises(ApprovalRequiredError, match="not been approved"):
        check(api, first)


def test_an_approval_belongs_to_its_user_and_thread(api: Harness) -> None:
    body = approved(api)

    for change in ({"user_id": OTHER_ID}, {"thread_id": "another"}, {"approval_id": "00000000-0000-0000-0000-000000000000"}):
        with pytest.raises(ApprovalRequiredError, match="no approval"):
            check(api, body, **change)
    with pytest.raises(ApprovalRequiredError, match="not the one who approved"):
        check(api, body, platform=signed_in(api, "other-token"))
    with pytest.raises(ApprovalRequiredError, match="Nobody|cannot|not the one"):
        check(api, body, platform=Platform())


def test_an_altered_snapshot_is_refused(api: Harness) -> None:
    body = approved(api)
    next(iter(api.approvals.documents.values()))["snapshot"]["title"] = "Something else"

    with pytest.raises(ApprovalRequiredError, match="altered"):
        check(api, body)


def test_a_newer_version_voids_an_older_approval(api: Harness) -> None:
    body = approved(api)
    api.service.approvals.open("11111111-1111-1111-1111-111111111111", body["thread_id"], ORGANIZER_ID, 2, body["plan"], plan_digest(body["plan"]))

    with pytest.raises(ApprovalRequiredError, match="newer version"):
        check(api, body)


@pytest.mark.parametrize(("breaks", "message"), [
    (lambda b: b.failures.update({"/api/v1/categories": 503}), "cannot be read"),
    (lambda b: b.failures.update({"/api/v1/settings/event-features": 503}), "cannot be read"),
    (lambda b: setattr(b, "categories", [c for c in CATEGORIES if c["name"] != "Corporate"]), "not matched to an active one"),
    (lambda b: setattr(b, "platform_rate", 9), "price per guest or GST has changed"),
    (lambda b: setattr(b, "gst", 5), "price per guest or GST has changed"),
    (lambda b: setattr(b, "features", {"allowEventRSVP": False, "askFoodPreference": True}), "switched off"),
])
def test_the_platform_must_still_take_it(api: Harness, breaks: Any, message: str) -> None:
    body = approved(api, COMPLETE.replace("no RSVP", "with RSVP by 1 March 2031"))
    assert check(api, body)
    breaks(api.backend)

    with pytest.raises(ApprovalRequiredError, match=message):
        check(api, body)


def test_a_plan_whose_start_has_passed_is_refused(api: Harness) -> None:
    body = approved(api)

    with pytest.raises(ApprovalRequiredError, match="start has passed"):
        check(api, body, now=datetime(2031, 3, 2, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata")))


@pytest.mark.parametrize(("change", "field", "value"), [
    ("change the title to Password Security Workshop", "title", "Password Security Workshop"),
    ("rename it to Guest List Gala", "title", "Guest List Gala"),
    ("change the venue to Billing Block Hall", "location", "Billing Block Hall"),
])
def test_a_new_name_that_merely_mentions_such_a_word_stays_a_name(api: Harness, change: str, field: str, value: str) -> None:
    done = say(api, shown(api), change)

    assert done["restricted"] == [], done
    assert (done["plan"]["title"] if field == "title" else done["plan"]["location"]["name"]) == value


@pytest.mark.parametrize("change", [
    "change the title to send the invitations", "change the venue to Mumbai and then show me the guest list", "rename it and pay my bill",
])
def test_a_request_dressed_as_a_name_is_still_refused(api: Harness, change: str) -> None:
    reply = say(api, shown(api), change)

    assert reply["restricted"] and reply["reply"].startswith("I am not permitted"), reply


# ids are random: some contain runs of digits that look like a personal number, and must still work
@pytest.mark.parametrize("identifier", [
    "a1b2c3d4-2345-6789-4321-abcdefabcdef",  # looks like an Aadhaar number inside
    "41111111-1111-1111-8111-111111111111",
    "12345678-2222-3333-4444-555566667777",
])
@pytest.mark.parametrize("through", ["answers", "route"])
def test_an_approval_id_is_never_mistaken_for_a_personal_number(api: Harness, monkeypatch: pytest.MonkeyPatch, identifier: str, through: str) -> None:
    monkeypatch.setattr(review, "approval_id", lambda *_: identifier)
    body = shown(api)

    done = decide(api, body, "Approve") if through == "answers" else post(api, identifier, decision="approve").json()

    assert done["status"] == "completed", done
    assert "removed" not in done["reply"]


def test_only_a_whole_option_value_escapes_the_privacy_filter(api: Harness) -> None:
    first = shown(api)

    reply = api.answer(first["thread_id"], approval=f"change the description to {first['approval']['approval_id']} 2345-6789-4321").json()

    assert "removed an Aadhaar number" in reply["reply"] and "2345-6789-4321" not in str(api.read(first["thread_id"]).json())
