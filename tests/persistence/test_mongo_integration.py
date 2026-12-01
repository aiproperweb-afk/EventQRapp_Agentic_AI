"""Opt-in tests against a real MongoDB: AGENT_TEST_MONGO_URI=mongodb://localhost:27017 pytest

Each run uses its own throw-away database and drops it afterwards. Never point this at a database with real data.
"""

import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from langgraph.checkpoint.mongodb import MongoDBSaver
from pymongo import MongoClient
from pymongo.database import Database

from app.graph.graph import build_agent_graph
from app.graph.review import nodes as review
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.indexes import ensure_indexes
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository, ThreadRunConflictError
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.platform import BackendPlatform
from app.services.thread_service import ThreadService
from app.tools.custom.backend import BackendClient
from app.tools.custom.user import get_current_user
from tests.fake_backend import ORGANIZER_ID, FakeBackend

URI = os.environ.get("AGENT_TEST_MONGO_URI")
pytestmark = pytest.mark.skipif(not URI, reason="AGENT_TEST_MONGO_URI is not set")


@pytest.fixture
def database() -> Iterator[Database]:
    client = MongoClient(URI, serverSelectionTimeoutMS=3000, tz_aware=True)
    name = f"lgpsm_agent_test_{uuid4().hex[:12]}"
    try:
        ensure_indexes(client[name])
        yield client[name]
    finally:
        client.drop_database(name)
        client.close()


def service_for(database: Database) -> AgentService:
    """A service as a freshly started process would build it: nothing is shared but the database."""
    return AgentService(
        graph=build_agent_graph(checkpointer=MongoDBSaver(database.client, db_name=database.name)),
        thread_service=ThreadService(ThreadRepository(database["agent_threads"])),
        message_repository=MessageRepository(database["agent_messages"]),
        run_repository=RunRepository(database["agent_runs"], database["agent_run_locks"], lock_ttl_seconds=60),
        approval_service=ApprovalService(ApprovalRepository(database["agent_approvals"])),
        write_repository=WriteRepository(database["agent_writes"]),
    )


def test_a_clarification_resumes_after_a_restart(database: Database) -> None:
    first = service_for(database).invoke({"thread_id": "t", "user_id": "u", "user_request": "Host an AI Summit in Goa"})
    second = service_for(database).invoke({"thread_id": "t", "user_id": "u", "user_request": "28 November 2031, a Summit for 300 guests, hosted by Goa Tech, contact 9876543210"})
    # the questions asked before the restart are answered by their ids after it
    answers = {"start_time": "10:00", "end_time": "17:00", "invitation_type": "PRINT", "session_choice": "SINGLE"}
    asked = [question["id"] for question in second["__interrupt__"][0].value["questions"]]
    third = service_for(database).invoke({"thread_id": "t", "user_id": "u"}, answers={name: answers[name] for name in asked})
    fourth = third
    if fourth["status"] == "needs_input":
        asked = [question["id"] for question in fourth["__interrupt__"][0].value["questions"]]
        answers["description"] = "NONE"
        fourth = service_for(database).invoke({"thread_id": "t", "user_id": "u"}, answers={name: answers[name] for name in asked})

    assert first["__interrupt__"]
    assert not {"date", "location", "host_name", "contact_number", "expected_guests"} & set(second["__interrupt__"][0].value["missing_fields"])
    assert fourth["status"] == "awaiting_approval"
    assert fourth["event_plan"]["billing"]["expected_guests"] == 300
    # the decision, too, is taken after a restart
    option = fourth["__interrupt__"][0].value["questions"][0]["options"][0]["value"]
    fifth = service_for(database).invoke({"thread_id": "t", "user_id": "u"}, answers={"approval": option})

    assert fifth["status"] == "approved"
    record = database["agent_approvals"].find_one({"approval_id": option.split(":")[1]})
    assert (record["status"], record["decider"], record["snapshot"]) == ("approved", "u", fourth["event_plan"])
    statuses = [r["status"] for r in database["agent_runs"].find().sort("created_at", 1)]
    assert statuses[-1] == "completed" and set(statuses[:-1]) == {"waiting"}


def test_a_failed_approval_is_never_applied_later(database: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    """The database checkpointer resumes a failed turn where it stopped: the old decision must not be acted on."""
    user = {"user_id": "u"}
    request = (
        "Create a Conference called Soil Summit in Pune on 2031-03-02 from 10am to 5pm, hosted by Soil Trust, contact 9876543210, "
        "digital invitations, no RSVP, no food preference, one session, no description, 10 guests"
    )
    first = service_for(database).invoke({"thread_id": "t", **user, "user_request": request})
    approve = first["__interrupt__"][0].value["questions"][0]["options"][0]["value"]
    real = review.read_platform

    def stops(state: dict) -> dict:
        monkeypatch.setattr(review, "read_platform", real)
        raise RuntimeError("stopped while approving")

    monkeypatch.setattr(review, "read_platform", stops)
    with pytest.raises(RuntimeError):
        service_for(database).invoke({"thread_id": "t", **user}, answers={"approval": approve})
    second = service_for(database).invoke({"thread_id": "t", **user, "user_request": "change the venue to Mumbai"})

    assert second["status"] == "awaiting_approval" and second["event_plan"]["location"] == {"name": "Mumbai"}
    assert [r["status"] for r in database["agent_approvals"].find().sort("revision", 1)] == ["superseded", "pending"]


def test_the_thread_lock_holds_in_the_database(database: Database) -> None:
    runs = RunRepository(database["agent_runs"], database["agent_run_locks"], lock_ttl_seconds=60)
    runs.acquire_thread_lock("t", "one")

    with pytest.raises(ThreadRunConflictError):
        runs.acquire_thread_lock("t", "two")
    runs.release_thread_lock("t", "one")
    runs.acquire_thread_lock("t", "two")


def test_an_unfinished_creation_resumes_after_a_restart(database: Database) -> None:
    backend = FakeBackend()
    backend.accepts_writes = True

    def signed_in() -> BackendPlatform:
        client = BackendClient("organizer-token", base_url="http://backend.test", transport=backend.transport, sleep=lambda _: None)
        return BackendPlatform(client, get_current_user(client))

    def send(**turn):
        state = {"thread_id": "t", "user_id": ORGANIZER_ID, "user_request": turn.pop("message", "")}
        return service_for(database).invoke(state, platform=signed_in(), **turn)

    def pick(result: dict, label: str) -> dict:
        (question,) = result["__interrupt__"][0].value["questions"]
        return {question["id"]: next(o["value"] for o in question["options"] if o["label"] == label)}

    shown = send(message=(
        "Create a Conference called Soil Summit in Pune on 2031-03-02 for 80 guests, hosted by Soil Trust, contact 9876543210, from 10am to 5pm, "
        "digital invitations, no RSVP, no food preference, no description. Sessions: Keynote 10am-11am; Field walk 2pm-5pm"
    ))
    backend.fail_write(None, carried_out=True)  # the event
    backend.fail_write(None, carried_out=True)  # Keynote
    backend.fail_write(400)
    paused = send(answers=pick(shown, "Approve"))
    assert paused["status"] == "execution_paused" and paused["event_id"] in backend.events

    done = send(answers=pick(paused, "Try again"))

    assert (done["status"], done["execution"]["status"]) == ("completed", "completed"), done
    assert len(backend.events) == 1 and [s["name"] for s in backend.sessions[done["event_id"]]] == ["Keynote", "Field walk"]
    assert database["agent_writes"].count_documents({"status": "done"}) == 3
    assert database["agent_threads"].find_one({"thread_id": "t"})["event_id"] == done["event_id"]
    read = service_for(database).read("t", ORGANIZER_ID)
    assert (read["status"], read["event_id"]) == ("completed", done["event_id"])
