"""Phase 10, through the agent API: an approved plan becomes exactly one event with its sessions, also after a failure or a restart,
and the result is reported only after reading it back. The real backend is checked by tests/contract.
"""

from datetime import timedelta
from typing import Any

import httpx
import pytest
from pymongo.errors import ConnectionFailure

from app.graph.execution import nodes as execution_nodes
from app.graph.graph import build_agent_graph
from app.persistence.write_repository import WriteRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.privacy import mask_event_id
from tests.api.harness import COMPLETE, WHO_AND_WHERE, Harness
from tests.api.test_approvals import decide, option, post, say, shown
from tests.fake_backend import ORGANIZER_ID, FakeBackend

EVENTS = "/api/v1/events"
TWO = (
    f"{WHO_AND_WHERE}, from 10am to 5pm, digital invitations, with RSVP by 1 March 2031, food options: Veg, Jain, no description. "
    "Sessions: Keynote 10am-11am; Field walk 2pm-5pm"
)
TIMEOUT = httpx.ReadTimeout("slow")


def posts(api: Harness) -> list[str]:
    return ["event" if path == EVENTS else body["name"] for path, body, _ in api.backend.sent]


def one_event(api: Harness, *sessions: str) -> str:
    """The platform holds exactly one event, with exactly these sessions."""
    (event_id,) = api.backend.events
    assert [s["name"] for s in api.backend.sessions.get(event_id, [])] == list(sessions)
    return event_id


def steps(body: dict) -> list[tuple[str, str]]:
    return [(step["label"], step["status"]) for step in body["execution"]["steps"]]


def choose(api: Harness, body: dict, label: str, token: str = "organizer-token") -> dict:
    reply = api.answer(body["thread_id"], token, execution=option(body, label))
    assert reply.status_code == 200, reply.text
    return reply.json()


def long_ago(api: Harness, **past: timedelta) -> None:
    """As if the agent's write records were this much older."""
    for record in api.writes.documents.values():
        for name, by in past.items():
            record[name] -= by


def paused(api: Harness, *failures: Any, message: str = TWO, after: int = 0) -> dict:
    """Approve a plan whose creation stops: the first `after` writes succeed, then the given failures."""
    body = shown(api, message)
    for _ in range(after):
        api.backend.fail_write(None, carried_out=True)
    for failure in failures:
        api.backend.fail_write(failure)
    reply = decide(api, body, "Approve")
    assert reply["status"] == "execution_paused", reply
    return reply


# ---------------------------------------------------------------- success
def test_approving_creates_the_event_and_its_sessions_and_reports_what_was_read_back(api: Harness) -> None:
    body = shown(api, TWO)
    assert "Approving creates the event straight away." in body["reply"] and api.backend.sent == []

    done = decide(api, body, "Approve")

    event = one_event(api, "Keynote", "Field walk")
    assert posts(api) == ["event", "Keynote", "Field walk"]
    assert (done["status"], done["event_id"], done["questions"]) == ("completed", event, [])
    assert done["plan"] == body["plan"] and done["approval"] == {**body["approval"], "status": "approved"}
    assert done["execution"]["checked"] is True and done["execution"]["differences"] == []
    assert steps(done) == [("Event 'Soil Summit'", "done"), ("Session 'Keynote'", "done"), ("Session 'Field walk'", "done")]
    assert [s["attempts"] for s in done["execution"]["steps"]] == [1, 1, 1]
    assert done["execution"]["steps"][0]["key"] == api.backend.sent[0][2]
    for words in ("is created. I read it back and it matches", "Keynote, Field walk", f"Event id: {mask_event_id(event)}", "add your guests",
                  "send the invitations", "billed", "Guests have received nothing yet."):
        assert words in done["reply"], words
    assert event not in done["reply"]
    # the report comes after reading both back
    reads = [c for c in api.backend.calls if c.startswith(f"GET {EVENTS}/")]
    assert reads[-2:] == [f"GET {EVENTS}/{event}", f"GET {EVENTS}/{event}/sessions"]
    assert api.threads.documents[body["thread_id"]]["event_id"] == event
    view = api.read(body["thread_id"]).json()
    assert (view["status"], view["event_id"], view["reply"], view["execution"]) == ("completed", event, done["reply"], done["execution"])
    assert view["history"][-1]["content"] == done["reply"]
    assert "organizer-token" not in str(api.writes.documents) + str(api.checkpoints.storage)


@pytest.mark.parametrize(("kind", "words"), [("printed cards only", "pay for and download the printed cards"), (
    "both digital and printed invitations", "send the invitations (e-mail is free; WhatsApp is billed) and download the printed cards")])
def test_the_next_steps_fit_the_invitations(api: Harness, kind: str, words: str) -> None:
    done = decide(api, shown(api, COMPLETE.replace("digital invitations", kind)), "Approve")

    assert done["status"] == "completed" and words in done["reply"], done["reply"]


def test_the_approvals_route_creates_too_and_only_once(api: Harness) -> None:
    body = shown(api)
    identifier = body["approval"]["approval_id"]

    done = post(api, identifier, decision="approve").json()
    repeated = post(api, identifier, decision="approve")

    assert done["status"] == "completed" and repeated.status_code == 409
    one_event(api, "Entry Session")
    assert len(api.backend.sent) == 2


def test_an_administrator_creates_for_the_organizer(api: Harness) -> None:
    body = shown(api, COMPLETE, "admin-token", organizer_id=ORGANIZER_ID)

    done = decide(api, body, "Approve", "admin-token")

    assert done["status"] == "completed", done
    assert api.backend.sent[0][1]["organizerId"] == ORGANIZER_ID


def test_a_new_request_afterwards_starts_a_new_event(api: Harness) -> None:
    first = decide(api, shown(api), "Approve")

    asked = say(api, first, "Create a Wedding called Asha Day in Pune")
    assert (asked["status"], asked["event_id"], asked["execution"]) == ("needs_input", None, None)
    kept = api.service.read(first["thread_id"], ORGANIZER_ID)
    assert (kept["execution"], kept["event_id"]) == ({}, None)  # nothing of the first event is carried into the second
    second = decide(api, shown_on(api, asked, COMPLETE.replace("Soil Summit", "Soil Day")), "Approve")

    assert second["status"] == "completed" and second["event_id"] != first["event_id"]
    assert len(api.backend.events) == 2 and second["approval"]["revision"] == 2


def shown_on(api: Harness, body: dict, message: str) -> dict:
    """A whole plan asked for on a thread whose questions are open."""
    reply = api.finish(say(api, body, message))
    assert reply["status"] == "awaiting_approval", reply
    return reply


# ---------------------------------------------------------------- nothing without approval, nothing without a sign-in
def test_a_rejected_plan_creates_nothing(api: Harness) -> None:
    done = decide(api, shown(api), "Reject")

    assert done["status"] == "rejected" and done["execution"] is None and api.backend.sent == []


def test_without_a_sign_in_an_approved_plan_stays_approved(api: Harness) -> None:
    service = api.service
    first = service.invoke({"thread_id": "offline", "user_id": "u", "user_request": COMPLETE})
    value = first["__interrupt__"][0].value
    assert "creates the event" not in value["question"]

    done = service.invoke({"thread_id": "offline", "user_id": "u"}, answers={"approval": value["questions"][0]["options"][0]["value"]})

    assert (done["status"], done["execution"]["status"]) == ("approved", "unavailable")
    assert api.writes.documents == {} and api.backend.sent == []


def test_a_plan_approved_before_execution_existed_is_never_created_by_itself(api: Harness) -> None:
    body = shown(api)
    config = {"configurable": {"thread_id": body["thread_id"]}}
    decided = decide(api, body, "Approve")
    api.backend.sent.clear()
    # as an earlier version of the service left it: approved, with nothing about carrying it out
    api.service.graph.update_state(config, {"status": "approved", "execution": {}, "event_id": None}, as_node="execution")

    view = api.read(decided["thread_id"]).json()
    after = say(api, body, "thanks")

    assert view["status"] == "approved" and "Nothing has been created" in view["reply"]
    assert after["status"] == "general_query_handled" and api.backend.sent == []


# ---------------------------------------------------------------- a failure keeps what was done, and the rest is resumed
def test_a_refused_event_is_explained_and_can_be_tried_again(api: Harness) -> None:
    reply = paused(api, httpx.Response(403, json={"success": False, "code": "VERIFICATION_REQUIRED", "message": "Verify your account first."}))

    assert [o["label"] for o in reply["questions"][0]["options"]] == ["Try again", "Stop here"] and not reply["questions"][0]["allow_custom"]
    assert "I could not create your event. Verify your account first." in reply["reply"]
    assert [status for _, status in steps(reply)] == ["failed", "pending", "pending"] and reply["event_id"] is None
    assert api.backend.events == {} and posts(api) == ["event"]

    done = choose(api, reply, "Try again")

    assert done["status"] == "completed" and done["execution"]["steps"][0]["attempts"] == 2
    one_event(api, "Keynote", "Field walk")


def test_a_failed_session_keeps_the_event_and_resumes_only_the_rest(api: Harness) -> None:
    reply = paused(api, 400, after=2)

    event = one_event(api, "Keynote")
    assert "only partly created" in reply["reply"] and reply["event_id"] == event
    assert [status for _, status in steps(reply)] == ["done", "done", "failed"]
    assert api.threads.documents[reply["thread_id"]]["event_id"] == event
    api.backend.sent.clear()

    done = choose(api, reply, "Try again")

    assert done["status"] == "completed" and posts(api) == ["Field walk"]
    assert one_event(api, "Keynote", "Field walk") == event


def test_an_unanswered_session_waits_and_is_then_resumed(api: Harness) -> None:
    reply = paused(api, TIMEOUT, after=1)
    assert [status for _, status in steps(reply)] == ["done", "unknown", "pending"]
    assert "not confirmed" in reply["reply"] and "did not answer in time" in reply["reply"]

    early = choose(api, reply, "Try again")
    assert early["status"] == "execution_paused" and "try again in a few minutes" in early["reply"]
    assert posts(api) == ["event", "Keynote"]
    long_ago(api, last_attempt_at=timedelta(minutes=3))
    done = choose(api, early, "Try again")

    assert done["status"] == "completed" and posts(api) == ["event", "Keynote", "Keynote", "Field walk"]
    one_event(api, "Keynote", "Field walk")


def test_an_unanswered_event_that_was_made_is_not_made_again(api: Harness) -> None:
    body = shown(api, TWO)
    api.backend.fail_write(TIMEOUT, carried_out=True)  # (the api fixture sends each request once)

    reply = decide(api, body, "Approve")
    assert reply["status"] == "execution_paused" and steps(reply)[0][1] == "unknown" and reply["event_id"] is None
    assert "could not confirm that your event was created" in reply["reply"] and "could not create" not in reply["reply"]
    done = choose(api, reply, "Try again")

    assert done["status"] == "completed" and posts(api) == ["event", "event", "Keynote", "Field walk"]
    assert api.backend.sent[0][2] == api.backend.sent[1][2]  # the same key
    one_event(api, "Keynote", "Field walk")


def test_trying_again_after_a_restart_continues_the_same_event(api: Harness) -> None:
    reply = paused(api, 503, after=2)
    before = one_event(api, "Keynote")
    old = api.service
    # a new process: the same database, nothing in memory
    api.service = AgentService(
        graph=build_agent_graph(checkpointer=api.checkpoints), thread_service=old.thread_service,
        message_repository=old.message_repository, run_repository=old.run_repository,
        approval_service=ApprovalService(old.approvals.repository), write_repository=WriteRepository(api.writes),
    )
    long_ago(api, last_attempt_at=timedelta(minutes=3))

    assert api.read(reply["thread_id"]).json()["questions"] == reply["questions"]
    done = choose(api, reply, "Try again")

    assert done["status"] == "completed" and one_event(api, "Keynote", "Field walk") == before


def crash_after_write(monkeypatch: pytest.MonkeyPatch, number: int, error: Exception) -> None:
    """The process fails just after the platform has carried out write `number`, before the agent hears of it."""
    real, count = FakeBackend.create, []

    def create(self: FakeBackend, *args: Any) -> httpx.Response:
        reply = real(self, *args)
        count.append(1)
        if len(count) == number:
            raise error
        return reply

    monkeypatch.setattr(FakeBackend, "create", create)


@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_turn_that_dies_during_any_write_still_ends_with_one_event_and_each_session_once(
    api: Harness, monkeypatch: pytest.MonkeyPatch, number: int
) -> None:
    body = shown(api, TWO)
    crash_after_write(monkeypatch, number, RuntimeError("the process died"))
    with pytest.raises(RuntimeError):
        api.answer(body["thread_id"], approval=option(body, "Approve"))
    sent = len(api.backend.sent)

    seen = api.read(body["thread_id"]).json()
    asked = say(api, body, "are you there?")

    assert seen["status"] == "execution_paused" and "interrupted" in seen["reply"]
    assert asked["status"] == "execution_paused" and "Creating your event was interrupted." in asked["reply"], asked
    assert len(api.backend.sent) == sent  # nothing more was sent without being asked to
    done = choose(api, asked, "Try again")

    assert done["status"] == "completed", done
    one_event(api, "Keynote", "Field walk")


@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_database_failure_while_recording_a_write_is_survived(api: Harness, monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    body = shown(api, TWO)
    real, count = WriteRepository.done, []

    def done_(self: WriteRepository, *args: Any) -> None:
        count.append(1)
        if len(count) == number:
            raise ConnectionFailure("gone")
        real(self, *args)

    monkeypatch.setattr(WriteRepository, "done", done_)
    failed = api.answer(body["thread_id"], approval=option(body, "Approve"))

    asked = say(api, body, "hello")
    done = choose(api, asked, "Try again")

    assert failed.status_code == 503 and done["status"] == "completed", done
    one_event(api, "Keynote", "Field walk")


@pytest.mark.parametrize("newer", ["Stop here", "words"])
@pytest.mark.parametrize("made", [0, 1])
def test_a_reply_that_failed_never_writes_for_a_later_one(api: Harness, monkeypatch: pytest.MonkeyPatch, newer: str, made: int) -> None:
    reply = paused(api, 400, after=made)
    crash_after_write(monkeypatch, 1, RuntimeError("the process died"))  # the next write is the event, or Keynote
    with pytest.raises(RuntimeError):
        api.answer(reply["thread_id"], execution=option(reply, "Try again"))
    sent = len(api.backend.sent)

    if newer == "words":
        after = say(api, reply, "wait, do not go on")
        assert after["status"] == "execution_paused", after
    else:
        after = choose(api, reply, "Stop here")
        assert after["status"] == "execution_stopped", after

    assert len(api.backend.sent) == sent and "Field walk" not in posts(api)


def test_a_choice_that_was_not_saved_is_asked_again(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    reply = paused(api, 400, after=1)
    sent, real, calls = len(api.backend.sent), execution_nodes._update, []

    def lost_once(node: str, *args: Any, **change: Any) -> dict:
        if node == "apply_resume" and not calls:
            calls.append(1)
            raise ConnectionFailure("the checkpoint could not be saved")
        return real(node, *args, **change)

    monkeypatch.setattr(execution_nodes, "_update", lost_once)
    failed = api.answer(reply["thread_id"], execution=option(reply, "Try again"))

    after = say(api, reply, "wait, do not go on")

    assert failed.status_code == 503 and after["status"] == "execution_paused", after
    # the old "Try again" is discarded; the newer words are what gets answered
    assert "I have not acted on that" in after["reply"] and len(api.backend.sent) == sent


# ---------------------------------------------------------------- what counts as a choice
@pytest.mark.parametrize("answer", [
    {"message": "yes, try again"}, {"message": "retry"}, {"answers": {"execution": "retry"}},
    {"answers": {"execution": "retry:00000000-0000-0000-0000-000000000000"}},
])
def test_only_the_offered_option_resumes(api: Harness, answer: dict) -> None:
    reply = paused(api, 400, after=1)
    sent = len(api.backend.sent)

    after = api.client.post(
        f"/api/agent/threads/{reply['thread_id']}/messages", json=answer, headers={"Authorization": "Bearer organizer-token"}
    ).json()

    assert after["status"] == "execution_paused" and "I have not acted on that" in after["reply"], after
    assert len(api.backend.sent) == sent and after["questions"] == reply["questions"]


def test_an_option_sent_with_a_message_does_nothing(api: Harness) -> None:
    reply = paused(api, 400, after=1)
    sent = len(api.backend.sent)

    after = api.answer(reply["thread_id"], message="but change the venue", execution=option(reply, "Try again")).json()

    assert after["status"] == "execution_paused" and len(api.backend.sent) == sent


@pytest.mark.parametrize(("message", "subject"), [("show my invoices", "payments"), ("what is my password?", "password")])
def test_restricted_requests_are_still_refused_while_waiting(api: Harness, message: str, subject: str) -> None:
    reply = paused(api, 400, after=1)

    after = say(api, reply, message)

    assert after["status"] == "execution_paused" and after["restricted"] and "I am not permitted" in after["reply"], after


def test_nobody_else_can_resume_or_stop_it(api: Harness) -> None:
    reply = paused(api, 400, after=1)
    sent = len(api.backend.sent)

    for token in ("other-token", "admin-token"):
        assert api.answer(reply["thread_id"], token, execution=option(reply, "Try again")).status_code == 404
        assert api.read(reply["thread_id"], token).status_code == 404
    assert post(api, reply["approval"]["approval_id"], decision="approve").status_code == 409
    assert len(api.backend.sent) == sent


def test_it_can_be_tried_only_so_often(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(execution_nodes, "MAX_ROUNDS", 1)
    reply = paused(api, 400, 400)
    retry = option(reply, "Try again")

    again = choose(api, reply, "Try again")

    assert [o["label"] for o in again["questions"][0]["options"]] == ["Stop here"] and "Trying again continues" not in again["reply"]
    forced = api.answer(reply["thread_id"], execution=retry).json()
    assert forced["status"] == "execution_paused" and len(api.backend.sent) == 2
    assert choose(api, forced, "Stop here")["status"] == "execution_stopped"


@pytest.mark.parametrize("identifier", ["a1b2c3d4-2345-6789-4321-abcdefabcdef", "41111111-1111-1111-8111-111111111111"])
def test_a_choice_is_never_mistaken_for_a_personal_number(api: Harness, monkeypatch: pytest.MonkeyPatch, identifier: str) -> None:
    monkeypatch.setattr("app.graph.review.nodes.approval_id", lambda *_: identifier)
    reply = paused(api, 400)

    done = choose(api, reply, "Try again")

    assert done["status"] == "completed" and "removed" not in done["reply"]


# ---------------------------------------------------------------- stopping, and failures nothing can be done about
def test_stopping_after_part_was_made_reports_what_is_there(api: Harness) -> None:
    reply = paused(api, 400, after=2)
    sent = len(api.backend.sent)

    done = choose(api, reply, "Stop here")

    event = one_event(api, "Keynote")
    assert (done["status"], done["event_id"], done["execution"]["checked"]) == ("execution_stopped", event, True)
    assert [(d["what"], d["found"]) for d in done["execution"]["differences"]] == [("Session 'Field walk'", "missing")]
    for words in ("stopped before finishing", f"Event id: {mask_event_id(event)}", "I read it back", "Field walk", "Put it right in the app"):
        assert words in done["reply"], words
    assert event not in done["reply"]
    assert len(api.backend.sent) == sent
    assert say(api, done, "thanks")["status"] == "general_query_handled" and len(api.backend.sent) == sent


def test_stopping_when_nothing_was_made_says_so(api: Harness) -> None:
    done = choose(api, paused(api, 400), "Stop here")

    assert done["status"] == "execution_stopped" and done["event_id"] is None
    assert "I have stopped. Nothing was created." in done["reply"] and api.backend.events == {}


def test_stopping_after_an_unanswered_event_does_not_say_nothing_was_made(api: Harness) -> None:
    reply = paused(api, TIMEOUT)

    done = choose(api, reply, "Stop here")

    assert "may have been created: check your events" in done["reply"] and "Nothing was created" not in done["reply"]


def test_stopping_when_it_cannot_be_read_back_says_so(api: Harness) -> None:
    reply = paused(api, 400, after=1)
    event = reply["event_id"]
    api.backend.failures[f"{EVENTS}/{event}"] = 503

    done = choose(api, reply, "Stop here")

    assert done["execution"]["checked"] is False and "could not read it back" in done["reply"] and "matches" not in done["reply"]


def test_an_event_too_long_unanswered_ends_with_a_warning(api: Harness) -> None:
    reply = paused(api, TIMEOUT)
    long_ago(api, first_attempt_at=timedelta(hours=24))
    sent = len(api.backend.sent)

    done = choose(api, reply, "Try again")

    assert done["status"] == "execution_stopped" and done["questions"] == [] and len(api.backend.sent) == sent
    assert "may have been created" in done["reply"] and "too old to repeat" in done["reply"]


def test_a_plan_that_may_no_longer_be_created_ends(api: Harness) -> None:
    reply = paused(api, 400)
    api.backend.platform_rate = 9

    done = choose(api, reply, "Try again")

    assert done["status"] == "execution_stopped" and api.backend.events == {}
    assert "Nothing was created." in done["reply"] and "price per guest or GST has changed" in done["reply"]


def test_a_session_added_in_the_app_at_other_times_is_left_alone(api: Harness) -> None:
    reply = paused(api, 400, after=1)
    api.backend.add_session(reply["event_id"], "Keynote", "2031-03-02T05:00:00.000Z", "2031-03-02T06:00:00.000Z")

    again = choose(api, reply, "Try again")
    done = choose(api, again, "Stop here")

    assert again["status"] == "execution_paused" and "already has a session called 'Keynote'" in again["reply"]
    assert [d["what"] for d in done["execution"]["differences"]] == ["Session 'Keynote'", "Session 'Field walk'"]


# ---------------------------------------------------------------- reported only after reading back
@pytest.mark.parametrize(("path", "failure"), [("", 503), ("/sessions", TIMEOUT), ("", httpx.Response(200, text="<html>")), ("", 404)])
def test_success_is_not_reported_until_it_has_been_read_back(api: Harness, monkeypatch: pytest.MonkeyPatch, path: str, failure: object) -> None:
    real, broken = FakeBackend.handle, [True]

    def handle(self: FakeBackend, request: httpx.Request) -> httpx.Response:
        # the read-back of the event, or of the sessions once they have all been sent
        wanted = request.method == "GET" and request.url.path.startswith(f"{EVENTS}/") and request.url.path.endswith(path or request.url.path[-24:])
        if broken and wanted and sum(len(s) for s in self.sessions.values()) == 2:
            if isinstance(failure, Exception):
                raise failure
            return failure if isinstance(failure, httpx.Response) else httpx.Response(failure, json={"success": False, "message": "no"})
        return real(self, request)

    monkeypatch.setattr(FakeBackend, "handle", handle)
    reply = decide(api, shown(api, TWO), "Approve")

    assert reply["status"] == "execution_paused", reply
    assert "could not read it back" in reply["reply"] and "matches" not in reply["reply"] and reply["execution"]["checked"] is False
    broken.clear()
    done = choose(api, reply, "Try again")
    assert done["status"] == "completed" and len(api.backend.sent) == 3


def alter_stored(monkeypatch: pytest.MonkeyPatch, change) -> None:
    real = FakeBackend.create

    def create(self: FakeBackend, *args: Any) -> httpx.Response:
        reply = real(self, *args)
        change(self)
        return reply

    monkeypatch.setattr(FakeBackend, "create", create)


def test_what_the_platform_changed_is_reported(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def switched_off(backend: FakeBackend) -> None:
        for event in backend.events.values():
            event["rsvp"] = {**event["rsvp"], "enabled": False}
            event["location"] = {"address": "Poona"}

    alter_stored(monkeypatch, switched_off)

    done = decide(api, shown(api, TWO), "Approve")

    assert done["status"] == "completed_with_differences" and done["execution"]["checked"]
    assert [(d["what"], d["approved"], d["found"]) for d in done["execution"]["differences"]] == [
        ("Location", "Pune", "Poona"), ("RSVP", "on", "off"),
    ]
    assert "differs from the plan you approved" in done["reply"] and "- Location: approved: Pune; on the platform: Poona" in done["reply"]
    assert "matches" not in done["reply"] and mask_event_id(done["event_id"]) in done["reply"]
    assert done["event_id"] not in done["reply"]


# ---------------------------------------------------------------- while it is running
def test_a_long_creation_keeps_its_hold_on_the_conversation(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    body = shown(api, TWO)
    real, held, second = FakeBackend.create, [], []

    def create(self: FakeBackend, *args: Any) -> httpx.Response:
        lock = api.locks.documents[body["thread_id"]]
        held.append(lock["expires_at"])
        lock["expires_at"] -= timedelta(seconds=59)  # nearly lapsed (it lasts 60 here)
        second.append(api.service.read(body["thread_id"], ORGANIZER_ID))
        return real(self, *args)

    monkeypatch.setattr(FakeBackend, "create", create)

    assert decide(api, body, "Approve")["status"] == "completed"
    # each session request was made under a renewed hold
    assert held[1] < held[2] and held[1] > held[0]
    assert api.locks.documents[body["thread_id"]]["active_run_id"] is None


def test_reading_while_it_is_being_created_says_so(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    reply = paused(api, 400, after=1)
    real, seen = FakeBackend.create, []

    def create(self: FakeBackend, *args: Any) -> httpx.Response:
        seen.append(api.read(reply["thread_id"]).json())
        return real(self, *args)

    monkeypatch.setattr(FakeBackend, "create", create)
    done = choose(api, reply, "Try again")

    assert done["status"] == "completed"
    # while each of the two sessions was being made
    assert [(view["status"], view["questions"]) for view in seen] == [("in_progress", [])] * 2
    assert api.read(reply["thread_id"]).json()["status"] == "completed"


def test_a_run_whose_hold_was_taken_over_stops_writing(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    body = shown(api, TWO)
    real = FakeBackend.create

    def create(self: FakeBackend, *args: Any) -> httpx.Response:
        api.locks.documents[body["thread_id"]]["active_run_id"] = "another-run"
        return real(self, *args)

    monkeypatch.setattr(FakeBackend, "create", create)

    late = api.answer(body["thread_id"], approval=option(body, "Approve"))

    assert late.status_code == 409 and posts(api) == ["event"]


def moved(period: dict, key: str) -> dict:
    return {**period, key: period[key].replace("T04:30", "T04:45").replace("T11:30", "T11:15").replace("T18:29", "T10:00")}


@pytest.mark.parametrize(("change", "what"), [
    (lambda e: e.update(status="CANCELLED"), "Status"),
    (lambda e: e.update(title="Soil"), "Event name"),
    (lambda e: e.update(description="Event Description"), "Description"),
    (lambda e: e.update(subcategoryId="661000000000000000000002"), "Type"),
    (lambda e: e.update(categoryId={"_id": "660000000000000000000002"}), "Type"),
    (lambda e: e.update(organizerId={"_id": ORGANIZER_ID[:-1] + "7"}), "Organizer"),
    (lambda e: e.update(location={"address": "Poona"}), "Location"),
    (lambda e: e.update(hostName="Someone"), "Host"),
    (lambda e: e.update(contactNumber="9000000000"), "Contact number"),
    (lambda e: e.update(schedule=moved(e["schedule"], "start")), "Starts"),
    (lambda e: e.update(schedule=moved(e["schedule"], "end")), "Ends"),
    (lambda e: e.update(invitationType="PRINT"), "Invitations"),
    (lambda e: e.update(rsvp={"enabled": False}), "RSVP"),
    (lambda e: e.update(rsvp=moved(e["rsvp"], "acceptanceLastDate")), "RSVP closes"),
    (lambda e: e.update(dietaryPreference={"enabled": False, "options": []}), "Food preference"),
    (lambda e: e.update(dietaryPreference={"enabled": True, "options": ["Veg"]}), "Food choices"),
])
def test_every_detail_of_the_event_is_compared(api: Harness, monkeypatch: pytest.MonkeyPatch, change, what: str) -> None:
    real = FakeBackend.data

    def stored(self: FakeBackend, path: str, *args: Any) -> Any:
        data = real(self, path, *args)
        if data and path.startswith(f"{EVENTS}/") and not path.endswith("/sessions"):
            data = dict(data)
            change(data)
        return data

    monkeypatch.setattr(FakeBackend, "data", stored)

    done = decide(api, shown(api, TWO), "Approve")

    assert done["status"] == "completed_with_differences", done["reply"]
    assert [d["what"] for d in done["execution"]["differences"]] == [what]


@pytest.mark.parametrize(("change", "found"), [
    (lambda s: s[:1], [("Session 'Field walk'", "missing")]),
    (lambda s: [*s, {**s[0], "_id": "680000000000000000000099"}], [("Session 'Keynote'", "2 times")]),
    (lambda s: [*s, {**s[0], "_id": "680000000000000000000099", "name": "Lunch"}], [("Session 'Lunch'", None)]),
    (lambda s: [{**s[0], "schedule": s[1]["schedule"]}, s[1]], [("Session 'Keynote'", None)]),
])
def test_every_session_is_compared(api: Harness, monkeypatch: pytest.MonkeyPatch, change, found: list) -> None:
    real, reads = FakeBackend.data, []

    def stored(self: FakeBackend, path: str, *args: Any) -> Any:
        data = real(self, path, *args)
        # only the read-back is changed, not the look the write tools take before sending
        if path.endswith("/sessions") and len(data) == 2:
            reads.append(1)
            return change(data)
        return data

    monkeypatch.setattr(FakeBackend, "data", stored)

    done = decide(api, shown(api, TWO), "Approve")

    got = [(d["what"], d["found"]) for d in done["execution"]["differences"]]
    assert done["status"] == "completed_with_differences" and [w for w, _ in got] == [w for w, _ in found], done["reply"]
    assert all(expected in (None, actual) for (_, actual), (_, expected) in zip(got, found, strict=True))

