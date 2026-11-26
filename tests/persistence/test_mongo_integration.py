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
from app.persistence.indexes import ensure_indexes
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository, ThreadRunConflictError
from app.persistence.thread_repository import ThreadRepository
from app.services.agent_service import AgentService
from app.services.thread_service import ThreadService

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
    )


def test_a_clarification_resumes_after_a_restart(database: Database) -> None:
    first = service_for(database).invoke({"thread_id": "t", "user_id": "u", "user_request": "Host an AI Summit in Goa"})
    second = service_for(database).invoke({"thread_id": "t", "user_id": "u", "user_request": "28 November 2031, a Summit for 300 guests, hosted by Goa Tech, contact 9876543210"})

    assert first["__interrupt__"]
    assert second["status"] == "plan_ready"
    assert second["event_plan"]["billing"]["expected_guests"] == 300
    assert [r["status"] for r in database["agent_runs"].find().sort("created_at", 1)] == ["waiting", "completed"]


def test_the_thread_lock_holds_in_the_database(database: Database) -> None:
    runs = RunRepository(database["agent_runs"], database["agent_run_locks"], lock_ttl_seconds=60)
    runs.acquire_thread_lock("t", "one")

    with pytest.raises(ThreadRunConflictError):
        runs.acquire_thread_lock("t", "two")
    runs.release_thread_lock("t", "one")
    runs.acquire_thread_lock("t", "two")
