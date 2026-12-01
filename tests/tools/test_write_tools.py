"""Phase 9: the write tools. Nothing is written without the matching approval, and a repeated call creates nothing twice.

Real replies are checked by tests/contract.
"""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.api.deps import backend_transport, get_agent_service
from app.graph.review.approvals import ApprovalRequiredError
from app.main import app
from app.persistence.write_repository import WriteRepository
from app.services.platform import BackendPlatform
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.events import create_event, get_event
from app.tools.custom.sessions import create_session, get_sessions
from app.tools.custom.user import get_current_user
from app.tools.custom.writing import WriteError, Writer
from app.utils.idempotency import event_key, session_key
from tests.api.harness import COMPLETE, WHO_AND_WHERE, Harness
from tests.fake_backend import CORPORATE, ORGANIZER_ID, FakeBackend
from tests.persistence.fakes import FakeCollection

NOW = datetime(2030, 6, 1, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
EVENTS = "/api/v1/events"
FULL = (
    f"{WHO_AND_WHERE}, from 10am to 5pm, both digital and printed invitations, with RSVP by 1 March 2031, food options: Veg, Jain, "
    "description: Our yearly day. Sessions: Keynote 10am-11am; Field walk 2pm-5pm"
)
TIMEOUT = httpx.ReadTimeout("slow")


class Setup:
    """A conversation that reached a plan, and a writer for the user who owns it."""

    def __init__(self, api: Harness, message: str = COMPLETE, token: str = "organizer-token", decision: str | None = "Approve", **body: str) -> None:
        self.api, self.backend, self.token = api, api.backend, token
        reply = api.finish(api.send(message, token, **body).json(), token)
        assert reply["status"] == "awaiting_approval", reply
        self.thread, self.approval, self.plan = reply["thread_id"], reply["approval"]["approval_id"], reply["plan"]
        if decision:
            self.decide(reply, decision)
        # from here on the stand-in takes writes
        self.backend.accepts_writes = True
        self.records = FakeCollection()
        self.clock = NOW
        self.waits: list[float] = []
        self.writer = self.writer_for(token)

    def decide(self, reply: dict, label: str) -> None:
        """The decision as the record holds it, without the run that would go on to create the event: the tools are called here."""
        identifier = reply["approval"]["approval_id"]
        owner = self.api.service.approvals.get(identifier)["user_id"]
        self.api.service.approvals.decide(identifier, "approved" if label == "Approve" else "rejected", owner)

    def writer_for(self, token: str) -> Writer:
        client = BackendClient(token, transport=self.backend.transport, sleep=self.waits.append)
        return Writer(
            BackendPlatform(client, get_current_user(client)), self.api.service.approvals, WriteRepository(self.records), now=lambda: self.clock
        )

    @property
    def which(self) -> dict[str, str]:
        return {"thread_id": self.thread, "approval_id": self.approval}

    def event(self, writer: Writer | None = None):
        return create_event(writer or self.writer, **self.which)

    def session(self, index: int = 0, writer: Writer | None = None):
        return create_session(writer or self.writer, index=index, **self.which)

    def posts(self, path: str = "") -> list[tuple]:
        return [sent for sent in self.backend.sent if sent[0].endswith(path)]

    def record(self, index: int | None = None) -> dict | None:
        key = event_key(self.approval) if index is None else session_key(self.approval, index)
        return WriteRepository(self.records).get(key)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch):
    harness = Harness()
    app.dependency_overrides[get_agent_service] = lambda: harness.service
    app.dependency_overrides[backend_transport] = lambda: harness.backend.transport
    yield harness
    app.dependency_overrides.clear()


def refusal(call) -> BackendError:
    with pytest.raises(BackendError) as error:
        call()
    return error.value


# ---------------------------------------------------------------- no approval, no write
@pytest.mark.parametrize("decision", [None, "Reject"])
def test_an_undecided_or_rejected_plan_creates_nothing(api: Harness, decision: str | None) -> None:
    setup = Setup(api, decision=decision)

    for call in (setup.event, setup.session):
        with pytest.raises(ApprovalRequiredError, match="not been approved"):
            call()

    assert setup.backend.sent == [] and setup.records.documents == {}


def test_another_users_approval_creates_nothing(api: Harness) -> None:
    setup = Setup(api)

    for token in ("other-token", "admin-token"):
        with pytest.raises(ApprovalRequiredError, match="no approval"):
            setup.event(setup.writer_for(token))

    assert setup.backend.sent == []


@pytest.mark.parametrize("change", [{"thread_id": "another-thread"}, {"approval_id": "00000000-0000-0000-0000-000000000000"}])
def test_an_approval_that_does_not_match_creates_nothing(api: Harness, change: dict) -> None:
    setup = Setup(api)

    with pytest.raises(ApprovalRequiredError, match="no approval"):
        create_event(setup.writer, **{**setup.which, **change})

    assert setup.backend.sent == []


def test_an_earlier_version_creates_nothing(api: Harness) -> None:
    setup = Setup(api, decision=None)
    api.send("change the venue to Mumbai", thread=setup.thread)

    with pytest.raises(ApprovalRequiredError):
        setup.event()

    assert setup.backend.sent == []


def test_an_altered_plan_creates_nothing(api: Harness) -> None:
    setup = Setup(api)
    api.approvals.documents[setup.approval]["snapshot"]["title"] = "Something else"

    with pytest.raises(ApprovalRequiredError, match="altered"):
        setup.event()

    assert setup.backend.sent == []


@pytest.mark.parametrize(("change", "reason"), [
    (lambda s: setattr(s.backend, "platform_rate", 4), "price"),
    (lambda s: setattr(s.backend, "gst", 12), "price"),
    (lambda s: setattr(s.backend, "categories", []), "event type"),
    (lambda s: setattr(s, "clock", datetime(2032, 1, 1, tzinfo=ZoneInfo("Asia/Kolkata"))), "start has passed"),
])
def test_a_plan_the_platform_would_no_longer_take_creates_nothing(api: Harness, change, reason: str) -> None:
    setup = Setup(api)
    change(setup)

    with pytest.raises(ApprovalRequiredError, match=reason):
        setup.event(setup.writer_for("organizer-token"))

    assert setup.backend.sent == []


def test_an_unreadable_platform_is_worth_trying_again(api: Harness) -> None:
    setup = Setup(api)
    setup.backend.failures["/api/v1/categories"] = 503

    error = refusal(setup.event)

    assert (error.code, error.retryable, error.may_have_happened) == ("PLATFORM_UNREADABLE", True, False)
    assert setup.backend.sent == []


def test_nothing_is_added_or_read_before_the_event_exists(api: Harness) -> None:
    setup = Setup(api)

    for call in (setup.session, lambda: get_event(setup.writer, **setup.which), lambda: get_sessions(setup.writer, **setup.which)):
        assert refusal(call).code == "EVENT_NOT_CREATED"

    assert setup.backend.sent == [] and not [c for c in setup.backend.calls if EVENTS in c]


def test_only_the_owner_of_the_plan_can_read_what_it_created(api: Harness) -> None:
    setup = Setup(api)
    setup.event()
    other = setup.writer_for("other-token")
    admin = setup.writer_for("admin-token")

    for writer in (other, admin):
        assert refusal(lambda w=writer: get_event(w, **setup.which)).code == "EVENT_NOT_CREATED"
        assert refusal(lambda w=writer: get_sessions(w, **setup.which)).code == "EVENT_NOT_CREATED"
        with pytest.raises(ApprovalRequiredError):
            setup.session(writer=writer)
    assert refusal(lambda: get_event(setup.writer, thread_id="another-thread", approval_id=setup.approval)).code == "EVENT_NOT_CREATED"


# ---------------------------------------------------------------- what is sent
def test_the_event_is_sent_as_approved(api: Harness) -> None:
    setup = Setup(api, FULL)

    done = setup.event()

    ((path, body, key),) = setup.backend.sent
    assert (path, done.outcome) == (EVENTS, "created")
    assert key == event_key(setup.approval) and re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key)
    assert body == {
        "title": "Soil Summit", "description": "Our yearly day", "categoryId": CORPORATE, "subcategoryId": "661000000000000000000001",
        "format": "PHYSICAL", "location": {"address": "Pune"}, "hostName": "Soil Trust", "contactNumber": "9876543210",
        "schedule": {"start": "2031-03-02T04:30:00.000Z", "end": "2031-03-02T11:30:00.000Z"}, "invitationType": "BOTH",
        "rsvp": {
            "enabled": True, "acceptanceLastDate": "2031-03-01T18:29:00.000Z", "allowAllInvited": True, "allowNotResponded": False,
            "allowDeclined": False,
        },
        "dietaryPreference": {"enabled": True, "title": "Dietary Preference", "options": ["Veg", "Jain"]},
        "cardInfo": {"primary": None, "secondary": None},
        "cardDisplay": {"title": True, "qr": True, "dateTime": True, "location": True, "inviteeName": False},
        "media": {"logoKey": ""},
    }


def test_what_the_plan_does_not_ask_stays_off(api: Harness) -> None:
    setup = Setup(api, COMPLETE.replace("digital invitations", "printed cards only"))

    setup.event()

    body = setup.backend.sent[0][1]
    assert body["description"] == "Soil Summit"  # as Add Event, not the backend's placeholder
    assert body["rsvp"] == {"enabled": False, "allowAllInvited": True, "allowNotResponded": False, "allowDeclined": False}
    assert body["dietaryPreference"] == {"enabled": False, "options": []}
    assert not {"organizerId", "organizerIds", "templateId", "pricing", "status"} & set(body)


def test_a_last_day_to_answer_on_the_last_day_ends_with_the_event(api: Harness) -> None:
    setup = Setup(api, COMPLETE.replace("no RSVP", "with RSVP by 2 March 2031"))

    setup.event()

    assert setup.backend.sent[0][1]["rsvp"]["acceptanceLastDate"] == "2031-03-02T11:30:00.000Z"


def test_an_administrator_names_the_organizer(api: Harness) -> None:
    setup = Setup(api, f"{COMPLETE}, for organizer Asha Organizer", "admin-token")

    setup.event()
    setup.session()

    body = setup.backend.sent[0][1]
    assert (body["organizerId"], body["organizerIds"]) == (ORGANIZER_ID, [ORGANIZER_ID])
    assert get_event(setup.writer, **setup.which).organizer_id == ORGANIZER_ID


def test_sessions_are_sent_as_approved_in_order(api: Harness) -> None:
    setup = Setup(api, FULL)
    event = setup.event().event_id

    first, second = setup.session(0), setup.session(1)

    assert (first.outcome, second.outcome, first.index, second.index) == ("created", "created", 0, 1)
    paths, bodies, keys = zip(*setup.posts("/sessions"), strict=True)
    assert set(paths) == {f"{EVENTS}/{event}/sessions"} and keys == (None, None)
    assert bodies[0] == {
        "name": "Keynote", "schedule": {"start": "2031-03-02T04:30:00.000Z", "end": "2031-03-02T05:30:00.000Z"}, "accessControl": "ONLY_ONCE",
        "validateAgainstOtherSessions": False, "inviteeSource": "NEW_LIST", "sourceSessionId": None,
    }
    assert [b["name"] for b in bodies] == ["Keynote", "Field walk"]


def test_a_later_session_waits_for_the_earlier_ones(api: Harness) -> None:
    setup = Setup(api, FULL)
    setup.event()

    assert refusal(lambda: setup.session(1)).code == "OUT_OF_ORDER"
    assert refusal(lambda: setup.session(2)).code == "NO_SUCH_SESSION"
    assert refusal(lambda: setup.session(-1)).code == "NO_SUCH_SESSION"
    assert setup.posts("/sessions") == []


# ---------------------------------------------------------------- repeats
def test_calling_again_creates_nothing_twice(api: Harness) -> None:
    setup = Setup(api, FULL)

    first = [setup.event(), setup.session(0), setup.session(1)]
    again = [setup.event(), setup.session(0), setup.session(1)]

    assert len(setup.backend.events) == 1 and len(setup.backend.sessions[first[0].event_id]) == 2 and len(setup.backend.sent) == 3
    assert [r.outcome for r in again] == ["already_recorded"] * 3
    assert [r.model_dump(exclude={"outcome"}) for r in again] == [r.model_dump(exclude={"outcome"}) for r in first]


def test_what_was_started_can_be_finished_after_the_platform_has_moved_on(api: Harness) -> None:
    setup = Setup(api, FULL)
    event = setup.event().event_id
    setup.backend.platform_rate = 5
    setup.clock = datetime(2031, 3, 2, 10, 30, tzinfo=ZoneInfo("Asia/Kolkata"))  # the event has begun
    later = setup.writer_for("organizer-token")

    assert setup.event(later).event_id == event
    assert setup.session(0, later).outcome == "created"


def test_no_record_holds_more_than_it_needs(api: Harness) -> None:
    setup = Setup(api)
    setup.event()
    setup.session()

    for record in setup.records.documents.values():
        assert set(record) == {
            "_id", "key", "approval_id", "thread_id", "user_id", "kind", "index", "status", "result_id", "attempts", "first_attempt_at",
            "last_attempt_at",
        }
        assert "organizer-token" not in str(record) and "9876543210" not in str(record)


# ---------------------------------------------------------------- the event: failures
@pytest.mark.parametrize("failure", [TIMEOUT, 500, 503])
def test_an_unanswered_event_request_is_repeated_with_the_same_key(api: Harness, failure: object) -> None:
    setup = Setup(api)
    # a timeout can follow the creation; after a server fault nothing was kept
    setup.backend.fail_write(failure, carried_out=failure is TIMEOUT)

    done = setup.event()

    assert done.outcome == "created" and len(setup.backend.events) == 1
    assert [sent[2] for sent in setup.backend.sent] == [event_key(setup.approval)] * 2
    assert setup.backend.sent[0][1] == setup.backend.sent[1][1] and setup.waits == [0.5]


def test_an_event_request_that_stays_unanswered_can_be_made_again_later(api: Harness) -> None:
    setup = Setup(api)
    setup.backend.fail_write(TIMEOUT, carried_out=True)
    setup.backend.fail_write(TIMEOUT)
    setup.backend.fail_write(TIMEOUT)

    error = refusal(setup.event)

    assert (error.code, error.retryable, error.may_have_happened, len(setup.backend.sent)) == ("TIMEOUT", True, True, 3)
    assert setup.record()["status"] == "started"
    setup.clock += timedelta(hours=1)
    assert setup.event().event_id in setup.backend.events and len(setup.backend.events) == 1


def test_an_unanswered_request_is_not_repeated_once_the_backend_has_forgotten_the_key(api: Harness) -> None:
    setup = Setup(api)
    for _ in range(3):
        setup.backend.fail_write(TIMEOUT, carried_out=True)
    refusal(setup.event)
    setup.clock += timedelta(hours=23)

    error = refusal(setup.event)

    assert (error.code, error.retryable, error.may_have_happened) == ("OUTCOME_UNKNOWN", False, True)
    assert len(setup.backend.sent) == 3 and len(setup.backend.events) == 1


def test_a_refused_repeat_still_says_the_event_may_be_there(api: Harness) -> None:
    setup = Setup(api)
    for _ in range(3):
        setup.backend.fail_write(TIMEOUT, carried_out=True)
    refusal(setup.event)
    setup.backend.platform_rate = 9

    error = refusal(lambda: setup.event(setup.writer_for("organizer-token")))

    assert (error.code, error.may_have_happened, len(setup.backend.sent)) == ("OUTCOME_UNKNOWN", True, 3)
    assert "price" in error.message and "Check in the app" in error.message
    # anyone else learns nothing about it
    with pytest.raises(ApprovalRequiredError):
        setup.event(setup.writer_for("other-token"))


def test_a_request_still_running_on_the_server_is_not_sent_again_at_once(api: Harness) -> None:
    setup = Setup(api)
    setup.backend.fail_write(httpx.Response(409, json={"success": False, "code": "REQUEST_IN_PROGRESS", "message": "Already being processed."}))

    error = refusal(setup.event)

    assert (error.code, error.retryable, error.may_have_happened, len(setup.backend.sent)) == ("REQUEST_IN_PROGRESS", True, True, 1)
    assert setup.record()["status"] == "started"
    assert setup.event().outcome == "created"


@pytest.mark.parametrize(("status", "code"), [
    (400, "REFUSED"), (401, "UNAUTHORIZED"), (403, "FORBIDDEN"), (404, "NOT_FOUND"), (422, "REFUSED"), (429, "RATE_LIMITED"),
])
def test_a_refused_event_is_not_retried_and_leaves_nothing(api: Harness, status: int, code: str) -> None:
    setup = Setup(api)
    setup.backend.fail_write(status)

    error = refusal(setup.event)

    assert (error.code, error.status, error.retryable, error.may_have_happened) == (code, status, False, False)
    assert len(setup.backend.sent) == 1 and setup.backend.events == {} and setup.record()["status"] == "refused"
    # once the reason is put right, it can be asked again, however much later
    setup.clock += timedelta(days=3)
    assert setup.event().outcome == "created" and setup.record()["first_attempt_at"] == setup.clock


def test_an_unverified_organizer_is_told_why(api: Harness) -> None:
    setup = Setup(api)
    setup.backend.fail_write(httpx.Response(403, json={"success": False, "code": "VERIFICATION_REQUIRED", "message": "Verify your account first."}))

    error = refusal(setup.event)

    assert (error.code, error.message, error.retryable) == ("VERIFICATION_REQUIRED", "Verify your account first.", False)


def test_a_refusal_after_silence_does_not_forget_the_first_attempt(api: Harness) -> None:
    setup = Setup(api)
    setup.backend.fail_write(TIMEOUT, carried_out=True)
    setup.backend.fail_write(401)

    error = refusal(setup.event)

    assert (error.code, error.retryable, error.may_have_happened, len(setup.backend.sent)) == ("UNAUTHORIZED", False, True, 2)
    assert setup.record()["status"] == "started"
    # and a refusal on a later call does not either
    setup.backend.fail_write(403)
    assert refusal(setup.event).may_have_happened
    assert setup.record()["status"] == "started"
    setup.backend.failures["/api/v1/categories"] = 503
    unreadable = refusal(lambda: setup.event(setup.writer_for("organizer-token")))
    assert (unreadable.code, unreadable.may_have_happened) == ("PLATFORM_UNREADABLE", True)
    setup.backend.failures.clear()
    assert setup.event().event_id in setup.backend.events and len(setup.backend.events) == 1


@pytest.mark.parametrize("reply", [
    httpx.Response(201, text="<html>"), httpx.Response(201, json={"success": True, "data": {}}),
    httpx.Response(201, json={"success": True, "data": {"eventId": "../billing"}}), httpx.Response(200, json={"success": False}),
    httpx.Response(302, headers={"Location": "https://elsewhere.test"}),
])
def test_an_event_reply_that_cannot_be_read_never_makes_a_second_event(api: Harness, reply: httpx.Response) -> None:
    setup = Setup(api)
    setup.backend.fail_write(reply, carried_out=True)

    error = refusal(setup.event)

    assert (error.retryable, error.may_have_happened, len(setup.backend.sent)) == (False, True, 1)
    assert setup.record()["status"] == "started"
    assert setup.event().event_id in setup.backend.events and len(setup.backend.events) == 1


def test_a_run_that_stopped_after_claiming_sends_the_same_key(api: Harness) -> None:
    setup = Setup(api)
    setup.writer.records.claim(setup.writer.record_of(event_key(setup.approval), **setup.which))

    assert setup.event().outcome == "created" and len(setup.backend.events) == 1


# ---------------------------------------------------------------- sessions: no help from the backend
def with_event(api: Harness, message: str = COMPLETE) -> tuple[Setup, str]:
    setup = Setup(api, message)
    return setup, setup.event().event_id


HOUR = ("2031-03-02T04:30:00.000Z", "2031-03-02T11:30:00.000Z")  # the one session of COMPLETE


@pytest.mark.parametrize("name", ["Entry Session", "  entry session "])
def test_a_session_already_there_is_not_made_again(api: Harness, name: str) -> None:
    setup, event = with_event(api)
    there = setup.backend.add_session(event, name, *HOUR)

    done = setup.session()

    assert (done.outcome, done.session_id) == ("found", there["_id"]) and setup.posts("/sessions") == []
    assert setup.session().outcome == "already_recorded"


def test_the_same_name_at_other_times_is_left_alone(api: Harness) -> None:
    setup, event = with_event(api)
    setup.backend.add_session(event, "Entry Session", HOUR[0], "2031-03-02T06:00:00.000Z")

    error = refusal(setup.session)

    assert (error.code, error.retryable) == ("SESSION_CONFLICT", False)
    assert setup.posts("/sessions") == [] and setup.record(0) is None


@pytest.mark.parametrize("failure", [TIMEOUT, 500, httpx.Response(201, text="<html>"), httpx.Response(201, json={"success": True, "data": {}})])
def test_a_session_made_without_a_usable_answer_is_recognised(api: Harness, failure: object) -> None:
    setup, event = with_event(api)
    setup.backend.fail_write(failure, carried_out=True)

    done = setup.session()

    assert done.outcome == "created" and done.session_id == setup.backend.sessions[event][0]["_id"]
    assert len(setup.posts("/sessions")) == 1 and len(setup.backend.sessions[event]) == 1


@pytest.mark.parametrize("failure", [TIMEOUT, 503, httpx.Response(201, text="<html>")])
def test_an_unanswered_session_is_not_sent_again_until_it_has_had_time_to_arrive(api: Harness, failure: object) -> None:
    setup, event = with_event(api)
    setup.backend.fail_write(failure)

    error = refusal(setup.session)

    assert error.may_have_happened and len(setup.posts("/sessions")) == 1 and setup.record(0)["status"] == "started"
    setup.clock += timedelta(seconds=119)
    waiting = refusal(setup.session)
    assert (waiting.code, waiting.retryable, len(setup.posts("/sessions"))) == ("IN_PROGRESS", True, 1)
    setup.clock += timedelta(seconds=1)
    assert setup.session().outcome == "created" and len(setup.backend.sessions[event]) == 1


def test_a_session_that_arrives_late_is_recognised(api: Harness) -> None:
    setup, event = with_event(api)
    setup.backend.fail_write(TIMEOUT)
    refusal(setup.session)
    setup.backend.add_session(event, "Entry Session", *HOUR)

    assert setup.session().outcome == "found"
    assert len(setup.posts("/sessions")) == 1 and len(setup.backend.sessions[event]) == 1


def test_a_session_arriving_while_it_is_being_taken_up_again_is_recognised(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    setup, event = with_event(api)
    setup.backend.fail_write(TIMEOUT)
    refusal(setup.session)
    setup.clock += timedelta(minutes=5)
    take_over = WriteRepository.take_over

    def arrives_now(self, key, **when):
        setup.backend.add_session(event, "Entry Session", *HOUR)
        return take_over(self, key, **when)

    monkeypatch.setattr(WriteRepository, "take_over", arrives_now)

    assert setup.session().outcome == "found"
    assert len(setup.posts("/sessions")) == 1 and len(setup.backend.sessions[event]) == 1


def test_a_session_another_call_is_sending_is_not_sent_here(api: Harness) -> None:
    setup, _ = with_event(api)
    setup.writer.records.claim(setup.writer.record_of(session_key(setup.approval, 0), **setup.which, index=0))

    assert refusal(setup.session).code == "IN_PROGRESS"
    assert setup.posts("/sessions") == []


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 429])
def test_a_refused_session_is_not_retried_and_can_be_asked_again(api: Harness, status: int) -> None:
    setup, event = with_event(api)
    setup.backend.fail_write(status)

    error = refusal(setup.session)

    assert (error.status, error.retryable, error.may_have_happened) == (status, False, False)
    assert len(setup.posts("/sessions")) == 1 and setup.record(0)["status"] == "refused"
    assert setup.session().outcome == "created" and len(setup.backend.sessions[event]) == 1


@pytest.mark.parametrize(("failure", "code", "retryable"), [
    (503, "UNAVAILABLE", True), (TIMEOUT, "TIMEOUT", True), (404, "NOT_FOUND", False),
])
def test_nothing_is_sent_when_the_sessions_cannot_be_read(api: Harness, failure: object, code: str, retryable: bool) -> None:
    setup, event = with_event(api)
    setup.backend.failures[f"{EVENTS}/{event}/sessions"] = failure

    error = refusal(setup.session)

    assert (error.code, error.retryable, error.may_have_happened) == (code, retryable, False)
    assert setup.posts("/sessions") == [] and setup.record(0) is None
    del setup.backend.failures[f"{EVENTS}/{event}/sessions"]
    assert setup.session().outcome == "created"


@pytest.mark.parametrize("data", [{"sessions": []}, [{"name": "Entry Session"}], ["x"]])
def test_nothing_is_sent_when_the_list_of_sessions_is_not_understood(api: Harness, monkeypatch: pytest.MonkeyPatch, data: object) -> None:
    setup, _ = with_event(api)
    real = FakeBackend.data
    monkeypatch.setattr(FakeBackend, "data", lambda self, path, *a: data if path.endswith("/sessions") else real(self, path, *a))

    assert refusal(setup.session).code == "BAD_RESPONSE"
    assert setup.posts("/sessions") == []


def test_a_list_too_long_to_check_stops_the_write(api: Harness) -> None:
    setup, event = with_event(api)
    for number in range(200):
        setup.backend.add_session(event, f"Added in the app {number}", *HOUR)

    assert refusal(setup.session).code == "TOO_MANY_SESSIONS"
    assert setup.posts("/sessions") == []


# ---------------------------------------------------------------- reading back
def test_the_event_and_sessions_are_read_back(api: Harness) -> None:
    setup = Setup(api, FULL)
    event = setup.event().event_id
    setup.session(0)
    setup.session(1)

    stored = get_event(setup.writer, **setup.which)
    sessions = get_sessions(setup.writer, **setup.which)

    assert (stored.event_id, stored.title, stored.status, stored.description) == (event, "Soil Summit", "PUBLISHED", "Our yearly day")
    assert (stored.category_id, stored.organizer_id, stored.location, stored.invitation_type) == (CORPORATE, ORGANIZER_ID, "Pune", "BOTH")
    assert stored.schedule.start == datetime.fromisoformat(setup.plan["schedule"]["start"])
    assert stored.rsvp.enabled and stored.food_preference.options == ("Veg", "Jain")
    assert "private@example.test" not in stored.model_dump_json()  # other details of the reply are dropped
    assert [s.name for s in sessions] == ["Keynote", "Field walk"]


@pytest.mark.parametrize("data", [{}, {"_id": "670000000000000000000099"}, "an event", None])
def test_an_event_reply_about_something_else_is_refused(api: Harness, monkeypatch: pytest.MonkeyPatch, data: object) -> None:
    setup, event = with_event(api)
    if isinstance(data, dict) and data:
        data = {**setup.backend.events[event], **data}
    reply = httpx.Response(200, json={"success": True, "data": data})
    writer = setup.writer
    monkeypatch.setattr(writer.client, "_transport", httpx.MockTransport(lambda _: reply))

    assert refusal(lambda: get_event(writer, **setup.which)).code == "BAD_RESPONSE"


# ---------------------------------------------------------------- the list of allowed calls
@pytest.mark.parametrize("path", [
    f"{EVENTS}/670000000000000000000001", f"{EVENTS}/670000000000000000000001/cancel", f"{EVENTS}/670000000000000000000001/invitees",
    f"{EVENTS}/670000000000000000000001/sessions/680000000000000000000001", f"{EVENTS}/670000000000000000000001/invitations/send",
    f"{EVENTS}/not-an-id/sessions", "/api/v1/billing/pay", "/api/v1/payments/verify", "/api/users", "/api/users/profile",
    "/api/v1/categories", "/api/v1/settings/pricing", f"{EVENTS}/",
])
def test_no_other_write_can_be_sent(path: str) -> None:
    backend = FakeBackend()
    client = BackendClient("organizer-token", base_url="http://backend.test", transport=backend.transport)

    error = refusal(lambda: client.post(path, {}))

    assert error.code == "NOT_PERMITTED" and backend.calls == []


def test_nothing_can_be_changed_or_deleted() -> None:
    assert not [name for name in ("put", "patch", "delete", "request") if hasattr(BackendClient, name)]


def test_the_conversation_cannot_write(api: Harness) -> None:
    """The stand-in fails any write unless a test of these tools lets it through, as every other test relies on."""
    client = BackendClient("organizer-token", transport=api.backend.transport)

    with pytest.raises(AssertionError, match="only reads"):
        client.post(EVENTS, {})
    assert WriteError.__mro__[1] is BackendError
