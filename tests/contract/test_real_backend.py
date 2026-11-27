"""Opt-in: the read tools and the agent API against the real backend, run locally on a throw-away database.

    AGENT_TEST_BACKEND_DIR=../Project/Backend/LGPSM-backend AGENT_TEST_MONGO_URI=mongodb://127.0.0.1:27017 pytest tests/contract

The backend folder must have its dist/ built and its node packages installed. Its .env is not read.
"""

import json
import os
import secrets
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.api.deps import get_agent_service
from app.core.config import get_settings
from app.graph.graph import build_agent_graph
from app.graph.planning.validation import requirement_problems
from app.graph.review.approvals import require_approval
from app.main import app
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.platform import BackendPlatform
from app.services.thread_service import ThreadService
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.billing import get_price
from app.tools.custom.categories import search_categories
from app.tools.custom.features import get_event_features
from app.tools.custom.user import find_organizers, get_current_user, get_organizer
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
                yield json.loads(line)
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


def create_payload(plan: dict) -> dict:
    """What creating this plan will send (the agent itself only reads until the write tools of phase 9)."""
    payload = {
        "title": plan["title"], "description": plan["description"] or plan["title"], "categoryId": plan["category"]["category_id"],
        "location": {"address": plan["location"]["name"]}, "hostName": plan["host"]["name"], "contactNumber": plan["host"]["contact_number"],
        "schedule": {"start": utc(plan["schedule"]["start"]), "end": utc(plan["schedule"]["end"])}, "invitationType": plan["invitation_type"],
        "rsvp": {"enabled": plan["rsvp"]["enabled"], "allowAllInvited": True, "allowNotResponded": False, "allowDeclined": False},
        "dietaryPreference": {"enabled": plan["food_preference"]["enabled"], "options": plan["food_preference"]["options"]},
    }
    if plan["category"]["subcategory_id"]:
        payload["subcategoryId"] = plan["category"]["subcategory_id"]
    if plan["rsvp"]["last_date"]:
        last = datetime.fromisoformat(f"{plan['rsvp']['last_date']}T23:59:00+05:30")
        payload["rsvp"]["acceptanceLastDate"] = utc(min(last, datetime.fromisoformat(plan["schedule"]["end"])).isoformat())
    return payload


def utc(value: str) -> str:
    return datetime.fromisoformat(value).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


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


def test_the_real_backend_accepts_every_approved_plan(backend: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", backend["url"])
    app.dependency_overrides[get_agent_service] = memory_service
    api = TestClient(app)
    answers = {"location": "Pune " * 9 + "Hall!", "host_name": "S" * 100, "title": "Soil " * 9 + "Meet!", "session_order": "TIME"}
    headers = {"Authorization": f"Bearer {backend['tokens']['organizer']}"}
    try:
        for case, message in ACCEPTED.items():
            body = api.post("/api/agent/threads", json={"message": message}, headers=headers).json()
            for _ in range(6):  # whatever a sentence did not settle is answered as a user would
                if body["status"] != "needs_input":
                    break
                reply = {}
                for q in body["questions"]:
                    reply[q["id"]] = answers.get(q["id"]) or q["options"][0]["value"]
                body = api.post(f"/api/agent/threads/{body['thread_id']}/messages", json={"answers": reply}, headers=headers).json()
            assert body["status"] == "awaiting_approval", (case, body)
            approval = body["approval"]["approval_id"]
            decided = api.post(f"/api/agent/approvals/{approval}", json={"decision": "approve"}, headers=headers).json()
            assert decided["status"] == "approved", (case, decided)
            # what a write tool would be given: the approved snapshot, checked again against the real platform
            client = client_for(backend, "organizer")
            plan = require_approval(
                memory_service().approvals, approval_id=approval, thread_id=body["thread_id"], user_id=backend["organizerId"],
                platform=BackendPlatform(client, get_current_user(client)), now=datetime.now(ZoneInfo("Asia/Kolkata")),
            )
            assert plan == decided["plan"]
            assert plan["category"]["status"] == "resolved", case

            created = post(backend, "organizer", "/api/v1/events", create_payload(plan))
            assert created.status_code == 201, (case, created.text)
            event_id = created.json()["data"]["eventId"]
            for item in plan["sessions"]:
                session = {"name": item["title"], "schedule": {"start": utc(item["start"]), "end": utc(item["end"])}}
                made = post(backend, "organizer", f"/api/v1/events/{event_id}/sessions", session)
                assert made.status_code == 201, (case, item, made.text)
            stored = httpx.get(f"{backend['url']}/api/v1/events/{event_id}", headers=headers, timeout=30).json()["data"]
            assert (stored["title"], stored["status"]) == (plan["title"], "PUBLISHED"), case
            assert utc(stored["schedule"]["start"].replace("Z", "+00:00")) == utc(plan["schedule"]["start"]), case
    finally:
        app.dependency_overrides.clear()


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
