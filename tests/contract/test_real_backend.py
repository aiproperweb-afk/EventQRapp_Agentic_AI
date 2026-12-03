"""Opt-in: the tools, the execution of approved plans and the agent API against the real backend, run locally on a throw-away database.

    AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://127.0.0.1:27017 pytest tests/contract

The backend folder must have its dist/ built and its node packages installed. Its .env is not read.
"""

import json
import os
import secrets
import subprocess
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from pymongo import MongoClient

from app.api.deps import backend_transport, get_agent_service
from app.core.config import get_settings
from app.graph.graph import build_agent_graph
from app.graph.planning.validation import requirement_problems
from app.graph.review.approvals import ApprovalRequiredError
from app.main import app
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.indexes import ensure_indexes
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.schemas.persistence import AgentWrite
from app.schemas.plan import EventPlan
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.platform import BackendPlatform
from app.services.thread_service import ThreadService
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.billing import get_price
from app.tools.custom.categories import search_categories
from app.tools.custom.events import create_event, get_event, rsvp_closes
from app.tools.custom.features import get_event_features
from app.tools.custom.sessions import create_session, get_sessions
from app.tools.custom.user import find_organizers, get_current_user, get_organizer
from app.tools.custom.writing import Writer
from app.utils.idempotency import event_key, session_key
from tests.persistence.fakes import FakeCollection

BACKEND = os.environ.get("AGENT_TEST_BACKEND_DIR")
MONGO = os.environ.get("AGENT_TEST_MONGO_URI")
pytestmark = pytest.mark.skipif(not (BACKEND and MONGO), reason="AGENT_TEST_BACKEND_DIR and AGENT_TEST_MONGO_URI are not set")


@pytest.fixture(scope="module")
def backend() -> Iterator[dict]:
    environment = {
        "PATH": os.environ["PATH"], "NODE_ENV": "test",
        "ATLAS_URL": f"{MONGO.rstrip('/')}/lgpsm_contract_{uuid4().hex[:10]}",
        "JWT_SECRET": secrets.token_hex(24), "JWT_REFRESH_SECRET": secrets.token_hex(24),
        # as deployed: an event made without a chosen card gets the standard card
        "MASTER_CARD_ONLY": "true",
    }
    fixture = Path(__file__).with_name("backend_fixture.js")
    # started from this folder, where there is no .env
    process = subprocess.Popen(["node", str(fixture), str(Path(BACKEND).resolve())], cwd=fixture.parent, env=environment, stdout=subprocess.PIPE, text=True)
    try:
        for line in process.stdout:
            if line.startswith('{"ready"'):
                yield json.loads(line) | {"database": environment["ATLAS_URL"]}
                break
        else:
            pytest.fail("The backend did not start (see its messages above).")
    finally:
        process.terminate()
        process.wait(timeout=30)


def client_for(backend: dict, who: str) -> BackendClient:
    return BackendClient(backend["tokens"][who], base_url=backend["url"])


def test_identity(backend: dict) -> None:
    user = get_current_user(client_for(backend, "organizer"))

    assert (user.user_id, user.role, user.full_name) == (backend["organizerId"], "ORGANIZER", "Asha Organizer")
    with pytest.raises(BackendError) as error:
        get_current_user(BackendClient("not-a-token", base_url=backend["url"]))
    assert error.value.code == "UNAUTHORIZED"


def test_categories_and_switches(backend: dict) -> None:
    categories = {c.name: c for c in search_categories(client_for(backend, "organizer"))}

    assert set(categories) == {"Corporate", "Social"}
    assert [s.name for s in categories["Corporate"].subcategories] == ["Conference"]
    assert get_event_features(client_for(backend, "organizer")).known


def test_prices(backend: dict) -> None:
    admin, organizer = client_for(backend, "admin"), client_for(backend, "organizer")

    own = get_price(admin, get_current_user(admin), backend["organizerId"])
    seen_by_organizer = get_price(organizer, get_current_user(organizer), backend["organizerId"])

    assert (own.rate_per_invitee, own.gst_percent, own.rate_source, own.gst_source) == (Decimal("2.5"), Decimal(18), "organizer_rate", "backend")
    # GET /api/v1/billing/rate: the organizer's own figures
    assert seen_by_organizer == own


def test_organizer_lookup(backend: dict) -> None:
    admin = client_for(backend, "admin")

    assert [o.label for o in find_organizers(admin, "Asha")] == ["Soil Trust"]
    assert get_organizer(admin, backend["organizerId"]).label == "Soil Trust"
    assert get_organizer(admin, "650000000000000000000077") is None


def memory_service() -> AgentService:
    if not _SERVICE:
        _SERVICE.append(AgentService(
            graph=build_agent_graph(checkpointer=MemorySaver()), thread_service=ThreadService(ThreadRepository(FakeCollection())),
            message_repository=MessageRepository(FakeCollection()), run_repository=RunRepository(FakeCollection(), FakeCollection()),
            approval_service=ApprovalService(ApprovalRepository(FakeCollection())),
            write_repository=WriteRepository(FakeCollection()),
        ))
    return _SERVICE[0]


_SERVICE: list[AgentService] = []


def test_the_agent_api_end_to_end(backend: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    app.dependency_overrides[get_agent_service] = memory_service
    api = TestClient(app)
    request = (
        "Create a Conference called Soil Summit in Pune on 2031-03-02 for 80 guests, hosted by Soil Trust, contact 9876543210, "
        "from 10am to 5pm, digital invitations, no RSVP, no food preference, one session, no description"
    )

    def send(message: str, who: str):
        return api.post("/api/agent/threads", json={"message": message}, headers={"Authorization": f"Bearer {backend['tokens'][who]}"})

    try:
        own = send(request, "organizer").json()
        for_them = send(request + ", for organizer Asha Organizer", "admin").json()
        # part of a name is offered for confirmation, with the real organizer's id
        partly = send(request + ", for organizer Asha", "admin").json()
        assert partly["missing_fields"] == ["organizer"]
        assert [option["value"] for option in partly["questions"][0]["options"]] == [backend["organizerId"]]

        assert own["status"] == for_them["status"] == "awaiting_approval"
        assert own["plan"]["category"]["category_id"] == backend["corporateId"]
        assert for_them["plan"]["organizer"] == {"organizer_id": backend["organizerId"], "name": "Soil Trust"}
        for plan in (own["plan"], for_them["plan"]):
            assert (plan["billing"]["rate_per_invitee"], plan["billing"]["rate_source"], plan["billing"]["total"]) == ("2.5", "organizer_rate", "236.00")

        # a bare request is turned into questions, with options from the real account and category list
        asked = send("create an event", "organizer").json()
        thread, offered = asked["thread_id"], {}
        answers = {
            "title": "Soil Day", "category": "Corporate", "subcategory": "Conference", "date": "2031-03-02", "start_time": "10:00",
            "end_time": "17:00", "location": "Pune", "invitation_type": "DIGITAL", "rsvp": "no", "food": "no", "session_choice": "SINGLE",
            "expected_guests": "SKIP", "description": "NONE",
        }
        for _ in range(8):
            if asked["status"] != "needs_input":
                break
            reply = {}
            for question in asked["questions"]:
                values = [option["value"] for option in question["options"]]
                offered[question["id"]] = values
                reply[question["id"]] = answers[question["id"]] if question["id"] in answers else values[0]
            asked = api.post(
                f"/api/agent/threads/{thread}/messages", json={"answers": reply}, headers={"Authorization": f"Bearer {backend['tokens']['organizer']}"}
            ).json()
        assert asked["status"] == "awaiting_approval", asked
        assert offered["category"] == ["Corporate", "Social"]
        assert offered["host_name"] == ["Soil Trust", "Asha Organizer"] and offered["contact_number"] == ["9876500000"]
        assert asked["plan"]["host"] == {"name": "Soil Trust", "contact_number": "9876500000"}

        refused = send("show me my invoices", "organizer").json()
        assert (refused["status"], refused["restricted"]) == ("not_permitted", ["payments"])
        assert send(request, "staff").status_code == 403
    finally:
        app.dependency_overrides.clear()


def post(backend: dict, who: str, path: str, body: dict) -> httpx.Response:
    return httpx.post(f"{backend['url']}{path}", json=body, headers={"Authorization": f"Bearer {backend['tokens'][who]}"}, timeout=60)


WHAT = "Create a Conference called Soil Summit in Pune on 2031-03-02 from 10am to 5pm for 80 guests, hosted by Soil Trust, contact 9876543210"
ACCEPTED = {
    "one session": f"{WHAT}, digital invitations, no RSVP, no food preference, one session, no description",
    "rsvp, food and sessions": (
        f"{WHAT}, both digital and printed invitations, with RSVP by 1 March 2031, food options: Veg, Jain, description: Our yearly day. "
        "Sessions: Keynote 10am-11am; Field walk 2pm-5pm"
    ),
    "several days": (
        "Create a Conference called Soil Week in Pune on 2-4 March 2031 from 10am to 5pm, hosted by Soil Trust, contact 9876543210, "
        "printed cards only, one session, no description, 10 guests"
    ),
    "overnight": (
        "Create a Wedding called Night Feast in Pune on 2031-03-02 from 8pm to 1am next day, hosted by Soil Trust, contact 9876543210, "
        "digital invitations, no RSVP, no food preference, one session, no description, 10 guests"
    ),
    "longest values": (
        f"Create a Conference called {'Soil ' * 9}Meet! in {'Pune ' * 9}Hall! on 2031-03-02 from 10am to 5pm, hosted by {'S' * 100}, "
        f"contact 9876543210, digital invitations, no RSVP, no food preference, one session, no description, 10 guests"
    ),
}


@pytest.fixture(scope="module")
def write_records() -> Iterator[WriteRepository]:
    """The agent's write records on the real (throw-away) database server."""
    client = MongoClient(MONGO, tz_aware=True, serverSelectionTimeoutMS=5000)
    name = f"lgpsm_agent_contract_{uuid4().hex[:10]}"
    ensure_indexes(client[name])
    try:
        yield WriteRepository(client[name]["agent_writes"])
    finally:
        client.drop_database(name)
        client.close()


@pytest.fixture
def api(backend: dict, write_records: WriteRepository, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    monkeypatch.setattr(memory_service(), "_write_repository", write_records)
    app.dependency_overrides[get_agent_service] = memory_service
    yield TestClient(app)
    app.dependency_overrides.clear()


def planned(api: TestClient, backend: dict, message: str, who: str = "organizer") -> dict:
    """A conversation taken to a plan awaiting its decision; whatever a sentence did not settle is answered as a user would."""
    answers = {"location": "Pune " * 9 + "Hall!", "host_name": "S" * 100, "title": "Soil " * 9 + "Meet!", "session_order": "TIME"}
    headers = {"Authorization": f"Bearer {backend['tokens'][who]}"}
    body = api.post("/api/agent/threads", json={"message": message}, headers=headers).json()
    for _ in range(6):
        if body["status"] != "needs_input":
            break
        reply = {q["id"]: answers.get(q["id"]) or q["options"][0]["value"] for q in body["questions"]}
        body = api.post(f"/api/agent/threads/{body['thread_id']}/messages", json={"answers": reply}, headers=headers).json()
    assert body["status"] == "awaiting_approval", (message, body)
    return body


def approve(api: TestClient, backend: dict, message: str, who: str = "organizer") -> dict:
    """An approved plan that has not been carried out, for calling the tools directly."""
    body = planned(api, backend, message, who)
    approval = body["approval"]["approval_id"]
    approvals = memory_service().approvals
    approvals.decide(approval, "approved", approvals.get(approval)["user_id"])
    return {"thread_id": body["thread_id"], "approval_id": approval, "plan": body["plan"]}


def choose(api: TestClient, backend: dict, body: dict, label: str, who: str = "organizer") -> dict:
    """Pick the option shown with this label, as a button would."""
    (question,) = body["questions"]
    value = next(o["value"] for o in question["options"] if o["label"] == label)
    reply = api.post(
        f"/api/agent/threads/{body['thread_id']}/messages", json={"answers": {question["id"]: value}},
        headers={"Authorization": f"Bearer {backend['tokens'][who]}"},
    )
    assert reply.status_code == 200, reply.text
    return reply.json()


def writer(backend: dict, records: WriteRepository, who: str = "organizer", transport: httpx.BaseTransport | None = None) -> Writer:
    client = BackendClient(backend["tokens"][who], base_url=backend["url"], transport=transport, sleep=lambda _: None)
    return Writer(BackendPlatform(client, get_current_user(client)), memory_service().approvals, records)


def events_on_the_platform(backend: dict) -> int:
    reply = httpx.get(f"{backend['url']}/api/v1/events", headers={"Authorization": f"Bearer {backend['tokens']['admin']}"}, timeout=30)
    return reply.json()["meta"]["total"]


class Lossy(httpx.BaseTransport):
    """Delivers each request to the real backend, then loses or spoils the answer to the next writes.

    "ok" leaves an answer as it is; "die" stops the agent's turn there, as a crash would.
    """

    def __init__(self, *spoil: str) -> None:
        self.spoil = list(spoil)
        self.replayed: list[str | None] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with httpx.HTTPTransport() as real:
            reply = real.handle_request(request)
            reply.read()
        if request.method == "POST":
            self.replayed.append(reply.headers.get("Idempotent-Replay"))
            how = self.spoil.pop(0) if self.spoil else "ok"
            if how == "timeout":
                raise httpx.ReadTimeout("the answer was lost", request=request)
            if how == "die":
                raise RuntimeError("the agent stopped")
            if how == "garble":
                return httpx.Response(201, text="<html>")
        return reply


def check_stored(writer_: Writer, which: dict, plan: dict, event_id: str) -> None:
    """The platform holds what was approved."""
    approved = EventPlan.model_validate(plan)
    event = get_event(writer_, **which)
    assert (event.event_id, event.status, event.title, event.description) == (event_id, "PUBLISHED", approved.title, approved.description or approved.title)
    assert (event.category_id, event.subcategory_id) == (approved.category.category_id, approved.category.subcategory_id)
    assert event.organizer_id == approved.organizer.organizer_id
    assert (event.location, event.host_name, event.contact_number) == (approved.location.name, approved.host.name, approved.host.contact_number)
    assert (event.schedule.start, event.schedule.end) == (approved.schedule.start, approved.schedule.end)
    assert event.invitation_type == approved.invitation_type
    assert (event.rsvp.enabled, event.rsvp.closes_at) == (approved.rsvp.enabled, rsvp_closes(approved) if approved.rsvp.enabled else None)
    assert (event.food_preference.enabled, list(event.food_preference.options)) == (approved.food_preference.enabled, approved.food_preference.options)
    stored = {(s.name, s.schedule.start, s.schedule.end) for s in get_sessions(writer_, **which)}
    assert stored == {(s.title, s.start, s.end) for s in approved.sessions} and len(get_sessions(writer_, **which)) == len(approved.sessions)


WHAT = "Create a Conference called Soil Summit in Pune on 2031-03-02 from 10am to 5pm for 80 guests, hosted by Soil Trust, contact 9876543210"
ONE_SESSION = f"{WHAT}, digital invitations, no RSVP, no food preference, one session, no description"
TWO_SESSIONS = (
    f"{WHAT}, both digital and printed invitations, with RSVP by 1 March 2031, food options: Veg, Jain, description: Our yearly day. "
    "Sessions: Keynote 10am-11am; Field walk 2pm-5pm"
)
ACCEPTED = {
    "one session": ONE_SESSION,
    "rsvp, food and sessions": TWO_SESSIONS,
    "rsvp until the last day": f"{WHAT}, digital invitations, with RSVP by 2 March 2031, no food preference, one session, no description",
    "several days": (
        "Create a Conference called Soil Week in Pune on 2-4 March 2031 from 10am to 5pm, hosted by Soil Trust, contact 9876543210, "
        "printed cards only, one session, no description, 10 guests"
    ),
    "overnight": (
        "Create a Wedding called Night Feast in Pune on 2031-03-02 from 8pm to 1am next day, hosted by Soil Trust, contact 9876543210, "
        "digital invitations, no RSVP, no food preference, one session, no description, 10 guests"
    ),
    "longest values": (
        f"Create a Conference called {'Soil ' * 9}Meet! in {'Pune ' * 9}Hall! on 2031-03-02 from 10am to 5pm, hosted by {'S' * 100}, "
        f"contact 9876543210, digital invitations, no RSVP, no food preference, one session, no description, 10 guests"
    ),
}


def test_the_write_tools_create_every_approved_plan_once(backend: dict, api: TestClient, write_records: WriteRepository) -> None:
    for case, message in ACCEPTED.items():
        job = approve(api, backend, message)
        which = {"thread_id": job["thread_id"], "approval_id": job["approval_id"]}
        assert job["plan"]["category"]["status"] == "resolved", case
        before = events_on_the_platform(backend)
        mine = writer(backend, write_records)

        made = [create_event(mine, **which)] + [create_session(mine, index=i, **which) for i in range(len(job["plan"]["sessions"]))]
        again = [create_event(mine, **which)] + [create_session(mine, index=i, **which) for i in range(len(job["plan"]["sessions"]))]

        assert [m.outcome for m in made] == ["created"] * len(made), case
        assert [m.outcome for m in again] == ["already_recorded"] * len(made), case
        assert events_on_the_platform(backend) == before + 1, case
        check_stored(mine, which, job["plan"], made[0].event_id)


def test_an_administrator_creates_for_the_organizer(backend: dict, api: TestClient, write_records: WriteRepository) -> None:
    job = approve(api, backend, f"{ONE_SESSION}, for organizer Asha Organizer", "admin")
    which = {"thread_id": job["thread_id"], "approval_id": job["approval_id"]}
    admin = writer(backend, write_records, "admin")

    event = create_event(admin, **which)
    create_session(admin, index=0, **which)

    assert get_event(admin, **which).organizer_id == backend["organizerId"]
    check_stored(admin, which, job["plan"], event.event_id)


@pytest.mark.parametrize("spoil", [("timeout",), ("timeout", "timeout"), ("garble",)])
def test_a_lost_answer_never_makes_a_second_event_or_session(
    backend: dict, api: TestClient, write_records: WriteRepository, spoil: tuple[str, ...]
) -> None:
    job = approve(api, backend, ONE_SESSION)
    which = {"thread_id": job["thread_id"], "approval_id": job["approval_id"]}
    before = events_on_the_platform(backend)
    lossy = Lossy(*spoil)
    mine = writer(backend, write_records, transport=lossy)

    if spoil == ("garble",):
        with pytest.raises(BackendError) as error:
            create_event(mine, **which)
        assert error.value.may_have_happened
    event = create_event(mine, **which)
    # the backend recognised the key and answered with the first result
    assert lossy.replayed == [None] + ["true"] * len(spoil)
    lossy.spoil = [spoil[0]]
    session = create_session(mine, index=0, **which)

    assert (event.outcome, session.outcome) == ("created", "created")
    assert events_on_the_platform(backend) == before + 1
    check_stored(writer(backend, write_records), which, job["plan"], event.event_id)


def test_a_repeat_without_the_agents_records_creates_nothing_twice(backend: dict, api: TestClient, write_records: WriteRepository) -> None:
    """As after a run that stopped between the platform's answer and the record of it."""
    job = approve(api, backend, ONE_SESSION)
    which = {"thread_id": job["thread_id"], "approval_id": job["approval_id"]}
    mine = writer(backend, write_records)
    event, session = create_event(mine, **which), create_session(mine, index=0, **which)
    before = events_on_the_platform(backend)

    for key in (event_key(job["approval_id"]), session_key(job["approval_id"], 0)):
        write_records.collection.update_one({"_id": key}, {"$set": {"status": "started", "result_id": None}})
    replayed = create_event(mine, **which)
    found = create_session(mine, index=0, **which)

    assert (replayed.event_id, found.session_id, found.outcome) == (event.event_id, session.session_id, "found")
    assert events_on_the_platform(backend) == before and len(get_sessions(mine, **which)) == 1


def test_the_platforms_refusal_is_reported_and_leaves_nothing(backend: dict, api: TestClient, write_records: WriteRepository) -> None:
    job = approve(api, backend, ONE_SESSION, "newcomer")
    which = {"thread_id": job["thread_id"], "approval_id": job["approval_id"]}
    before = events_on_the_platform(backend)

    with pytest.raises(BackendError) as error:
        create_event(writer(backend, write_records, "newcomer"), **which)

    assert (error.value.code, error.value.status, error.value.retryable, error.value.may_have_happened) == ("VERIFICATION_REQUIRED", 403, False, False)
    assert events_on_the_platform(backend) == before
    assert write_records.get(event_key(job["approval_id"]))["status"] == "refused"
    # someone else's approval is no approval
    with pytest.raises(ApprovalRequiredError):
        create_event(writer(backend, write_records), **which)


def test_approving_in_the_conversation_creates_each_event_once_and_checks_it(
    backend: dict, api: TestClient, write_records: WriteRepository
) -> None:
    for case, message in ACCEPTED.items():
        body = planned(api, backend, message)
        before = events_on_the_platform(backend)

        done = choose(api, backend, body, "Approve")

        assert (done["status"], done["execution"]["differences"], done["execution"]["checked"]) == ("completed", [], True), (case, done["reply"])
        assert events_on_the_platform(backend) == before + 1, case
        which = {"thread_id": body["thread_id"], "approval_id": body["approval"]["approval_id"]}
        check_stored(writer(backend, write_records), which, done["plan"], done["event_id"])


def test_an_administrators_approval_creates_for_the_organizer(backend: dict, api: TestClient, write_records: WriteRepository) -> None:
    body = planned(api, backend, f"{TWO_SESSIONS}, for organizer Asha Organizer", "admin")

    done = choose(api, backend, body, "Approve", "admin")

    assert (done["status"], done["execution"]["differences"]) == ("completed", []), done["reply"]
    assert done["plan"]["organizer"]["organizer_id"] == backend["organizerId"]


@pytest.mark.parametrize("number", [1, 2, 3])
def test_a_turn_that_dies_during_any_write_ends_with_one_event_on_the_real_backend(
    backend: dict, api: TestClient, write_records: WriteRepository, number: int
) -> None:
    body = planned(api, backend, TWO_SESSIONS)
    before = events_on_the_platform(backend)
    lossy = Lossy(*["ok"] * (number - 1), "die")
    app.dependency_overrides[backend_transport] = lambda: lossy
    headers = {"Authorization": f"Bearer {backend['tokens']['organizer']}"}
    approval = next(o["value"] for o in body["questions"][0]["options"] if o["label"] == "Approve")
    messages = f"/api/agent/threads/{body['thread_id']}/messages"
    with pytest.raises(RuntimeError):
        api.post(messages, json={"answers": {"approval": approval}}, headers=headers)

    asked = api.post(messages, json={"message": "hello"}, headers=headers).json()
    assert asked["status"] == "execution_paused", asked
    done = choose(api, backend, asked, "Try again")

    assert (done["status"], done["execution"]["differences"]) == ("completed", []), done["reply"]
    assert events_on_the_platform(backend) == before + 1
    which = {"thread_id": body["thread_id"], "approval_id": body["approval"]["approval_id"]}
    check_stored(writer(backend, write_records), which, done["plan"], done["event_id"])


def test_an_account_verified_after_a_refusal_can_try_again(backend: dict, api: TestClient) -> None:
    body = planned(api, backend, ONE_SESSION, "newcomer")
    before = events_on_the_platform(backend)

    refused = choose(api, backend, body, "Approve", "newcomer")

    assert refused["status"] == "execution_paused" and "Verify your email address" in refused["reply"], refused
    assert events_on_the_platform(backend) == before
    with MongoClient(backend["database"]) as client:
        users = client.get_default_database()["users"]
        users.update_one({"email": "farid@contract.test"}, {"$set": {"emailConfirmedAt": datetime.now(ZoneInfo("UTC"))}})
    try:
        done = choose(api, backend, refused, "Try again", "newcomer")
    finally:
        with MongoClient(backend["database"]) as client:
            client.get_default_database()["users"].update_one({"email": "farid@contract.test"}, {"$unset": {"emailConfirmedAt": ""}})

    assert done["status"] == "completed" and events_on_the_platform(backend) == before + 1, done


def test_the_write_records_are_claimed_once_on_a_real_database(write_records: WriteRepository) -> None:
    now = datetime.now(ZoneInfo("UTC")).replace(microsecond=0)
    record = AgentWrite(key="claim-test", approval_id="a", thread_id="t", user_id="u", kind="EVENT", first_attempt_at=now, last_attempt_at=now)

    assert [write_records.claim(record), write_records.claim(record)] == ["new", "unfinished"]
    assert not write_records.take_over("claim-test", quiet_since=now - timedelta(seconds=1), now=now)
    assert write_records.take_over("claim-test", quiet_since=now, now=now + timedelta(seconds=1))
    assert not write_records.take_over("claim-test", quiet_since=now, now=now)
    write_records.refused("claim-test", now)
    assert write_records.claim(record) == "new"
    write_records.done("claim-test", "r", now)
    write_records.refused("claim-test", now)
    assert write_records.claim(record) == "done" and write_records.get("claim-test")["first_attempt_at"] == now


def test_the_real_backend_refuses_what_validation_refuses(backend: dict) -> None:
    """The limits the agent checks are the backend's: each of these is refused by both."""
    category = search_categories(client_for(backend, "organizer"))
    corporate = next(c for c in category if c.name == "Corporate")
    good = {
        "title": "Soil Summit", "description": "A day", "categoryId": corporate.id, "subcategoryId": corporate.subcategories[0].id,
        "location": {"address": "Pune"}, "hostName": "Soil Trust", "contactNumber": "9876543210",
        "schedule": {"start": "2031-03-02T04:30:00.000Z", "end": "2031-03-02T11:30:00.000Z"}, "invitationType": "DIGITAL",
    }
    requirements = {"title": "Soil Summit", "location": "Pune", "date": "2031-03-02", "start_time": "10:00", "end_time": "17:00"}
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    for change, local, field in (
        ({"title": "x" * 51}, {"title": "x" * 51}, "title"),
        ({"title": "🎉" * 51}, {"title": "🎉" * 51}, "title"),
        ({"location": {"address": "🎉" * 51}}, {"location": "🎉" * 51}, "location"),
        ({"hostName": "x" * 101}, {"host_name": "x" * 101}, "host_name"),
        ({"description": "x" * 181}, {"description": "x" * 181}, "description"),
        ({"schedule": {"start": "2020-03-02T04:30:00.000Z", "end": "2020-03-02T11:30:00.000Z"}}, {"date": "2020-03-02"}, "date"),
        ({"schedule": {"start": "2031-03-02T11:30:00.000Z", "end": "2031-03-02T04:30:00.000Z"}}, {"start_time": "17:00", "end_time": "10:00"}, "end_time"),
        ({"dietaryPreference": {"enabled": True, "options": []}}, None, "food_options"),
    ):
        reply = post(backend, "organizer", "/api/v1/events", {**good, **change})
        assert reply.status_code == 400, (field, reply.status_code, reply.text)
        if local is not None:
            assert field in requirement_problems({**requirements, **local}, now), field
    # a host name the request check allows but the database does not: 51 emoji are 102 to it
    assert post(backend, "organizer", "/api/v1/events", {**good, "hostName": "🎉" * 51}).status_code >= 400
    assert "host_name" in requirement_problems({**requirements, "host_name": "🎉" * 51}, now)

    # the longest values the agent lets through are accepted, with the standard card and no card chosen
    longest = {"title": "🎉" * 50, "location": {"address": "🎉" * 50}, "hostName": "🎉" * 50, "description": "🎉" * 180}
    accepted = post(backend, "organizer", "/api/v1/events", {**good, **longest})
    assert accepted.status_code == 201, accepted.text
    event_id = accepted.json()["data"]["eventId"]
    outside = {"name": "Late", "schedule": {"start": "2031-03-02T12:00:00.000Z", "end": "2031-03-02T13:00:00.000Z"}}
    backwards = {"name": "Back", "schedule": {"start": "2031-03-02T06:00:00.000Z", "end": "2031-03-02T05:00:00.000Z"}}
    hour = {"start": "2031-03-02T05:00:00.000Z", "end": "2031-03-02T06:00:00.000Z"}
    for session in (outside, backwards, {"name": "x" * 101, "schedule": hour}, {"name": "🎉" * 51, "schedule": hour}):
        assert post(backend, "organizer", f"/api/v1/events/{event_id}/sessions", session).status_code >= 400, session
    longest_session = post(backend, "organizer", f"/api/v1/events/{event_id}/sessions", {"name": "🎉" * 50, "schedule": hour})
    assert longest_session.status_code == 201, longest_session.text


def test_tasks_on_an_existing_event(backend: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every task the assistant offers, said in the chat and confirmed, against the platform's real rules and reply shapes."""
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    app.dependency_overrides[get_agent_service] = memory_service
    api = TestClient(app)
    headers = {"Authorization": f"Bearer {backend['tokens']['organizer']}"}

    def read(path: str) -> object:
        return httpx.get(f"{backend['url']}{path}", headers=headers, timeout=60).json().get("data")

    def say(message: str) -> dict:
        return api.post("/api/agent/threads", json={"message": message}, headers=headers).json()

    def answer(reply: dict, **answers: str) -> dict:
        return api.post(f"/api/agent/threads/{reply['thread_id']}/messages", json={"answers": answers}, headers=headers).json()

    def done(reply: dict, typed: str = "") -> str:
        assert reply["status"] == "needs_input" and [q["id"] for q in reply["questions"]] == ["task_confirm"], reply
        after = answer(reply, task_confirm=typed or reply["questions"][0]["options"][0]["value"])
        assert after["status"] == "task_done" and "Done." in after["reply"], after
        return after["reply"]

    try:
        made = httpx.post(f"{backend['url']}/api/v1/events", headers=headers, timeout=60, json={
            "title": "Task Summit", "categoryId": backend["corporateId"], "location": {"address": "Pune"}, "hostName": "Soil Trust",
            "contactNumber": "9876543210", "schedule": {"start": "2031-04-02T04:30:00.000Z", "end": "2031-04-02T11:30:00.000Z"},
        }).json()
        event_id = made["data"]["eventId"]
        session = post(backend, "organizer", f"/api/v1/events/{event_id}/sessions", {"name": "Main", "schedule": {"start": "2031-04-02T04:30:00.000Z", "end": "2031-04-02T11:30:00.000Z"}})
        assert session.status_code == 201, session.text

        done(say("change the name from task summit to Task Run1"))
        done(say("change the venue of Task Run1 to Town Hall and the date to 12 June 2031"))
        event = read(f"/api/v1/events/{event_id}")
        assert (event["title"], event["location"]["address"], event["schedule"]["start"]) == ("Task Run1", "Town Hall", "2031-06-12T04:30:00.000Z")
        assert read(f"/api/v1/events/{event_id}/sessions")[0]["schedule"]["start"] == "2031-06-12T04:30:00.000Z"

        done(answer(say("add guest Ravi Kumar to Task Run1, ravi@example.com for 2 people"), person_phone="SKIP"))
        assert [g["name"] for g in read(f"/api/v1/events/{event_id}/invitees")] == ["Ravi Kumar"]
        done(say("remove guest Ravi from Task Run1"))
        assert read(f"/api/v1/events/{event_id}/invitees") == []

        # this test server cannot send e-mail, so the platform refuses the new account and the assistant says so
        wanted = answer(say("add a system user Meena Das, meena@example.com"), person_phone="SKIP")
        refused = answer(wanted, task_confirm=wanted["questions"][0]["options"][0]["value"])
        assert "was not added" in refused["reply"], refused
        assert post(backend, "organizer", "/api/users", {"fullName": "Meena Das", "email": "meena@example.com", "role": "SYSTEM_USER", "password": "Temp-pass-1234"}).status_code == 201
        done(say("assign Meena to the Task Run1 event"))
        assert len(read(f"/api/v1/events/{event_id}/assignments")) == 1
        done(say("unassign Meena from Task Run1"))
        assert read(f"/api/v1/events/{event_id}/assignments") == []

        done(say("cancel the Task Run1 event"))
        assert read(f"/api/v1/events/{event_id}")["status"] == "CANCELLED"
        done(say("delete the Task Run1 event"), typed="Task Run1")
        assert httpx.get(f"{backend['url']}/api/v1/events/{event_id}", headers=headers, timeout=60).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_an_administrators_tasks_on_an_organizers_event(backend: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    app.dependency_overrides[get_agent_service] = memory_service
    api = TestClient(app)
    headers = {"Authorization": f"Bearer {backend['tokens']['admin']}"}

    def done(message: str, **answers: str) -> None:
        reply = api.post("/api/agent/threads", json={"message": message}, headers=headers).json()
        path = f"/api/agent/threads/{reply['thread_id']}/messages"
        if answers:
            reply = api.post(path, json={"answers": answers}, headers=headers).json()
        assert [q["id"] for q in reply["questions"]] == ["task_confirm"], reply
        after = api.post(path, json={"answers": {"task_confirm": reply["questions"][0]["options"][0]["value"]}}, headers=headers).json()
        assert "Done." in after["reply"], after

    try:
        made = post(backend, "organizer", "/api/v1/events", {
            "title": "Admin Check", "categoryId": backend["corporateId"], "location": {"address": "Pune"}, "hostName": "Soil Trust",
            "contactNumber": "9876543210", "schedule": {"start": "2031-05-02T04:30:00.000Z", "end": "2031-05-02T11:30:00.000Z"},
        }).json()["data"]["eventId"]
        assert post(backend, "admin", "/api/users", {"fullName": "Nila Roy", "email": "nila@example.com", "role": "SYSTEM_USER", "password": "Temp-pass-1234", "organizerId": backend["organizerId"]}).status_code == 201
        done("change the venue of Admin Check to Town Hall")
        done("add guest Ravi Kumar to Admin Check, ravi@example.com for 1 people", person_phone="SKIP")
        done("remove guest Ravi from Admin Check")
        done("assign Nila to the Admin Check event")
        done("unassign Nila from Admin Check")
        done("cancel the Admin Check event")
        assert made
    finally:
        app.dependency_overrides.clear()
