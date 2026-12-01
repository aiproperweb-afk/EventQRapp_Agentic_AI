from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.mongodb import MongoDBSaver
from pymongo import MongoClient

from app.graph.graph import build_agent_graph
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.checkpointer import build_checkpointer
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import (
    RunRepository,
    ThreadRunConflictError,
)
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.thread_service import ThreadService
from app.utils.errors import PersistenceUnavailableError
from tests.persistence.fakes import FakeCollection


def test_checkpointer_uses_configured_mongodb_collections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    database = MagicMock()
    collection = MagicMock()
    collection.list_indexes.return_value = []
    client.__getitem__.return_value = database
    database.__getitem__.return_value = collection
    monkeypatch.setattr(
        "app.persistence.checkpointer.get_mongo_client",
        lambda: client,
    )
    monkeypatch.setattr(
        "app.persistence.checkpointer.get_settings",
        lambda: SimpleNamespace(mongo_database_name="agent-tests"),
    )

    checkpointer = build_checkpointer()

    assert isinstance(checkpointer, MongoDBSaver)
    client.__getitem__.assert_called_once_with("agent-tests")
    assert collection.create_index.call_count == 2


def test_checkpoint_state_persists_and_resumes_by_thread_id() -> None:
    checkpointer = MemorySaver()
    graph = build_agent_graph(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": "checkpoint-thread"}}

    initial = graph.invoke(
        {
            "thread_id": "checkpoint-thread",
            "user_request": "Create a conference",
        },
        config=config,
    )
    checkpoint = graph.get_state(config)
    resumed = graph.invoke(
        {"thread_id": "checkpoint-thread"},
        config=config,
    )

    assert checkpoint.values["user_request"] == "Create a conference"
    assert resumed["user_request"] == initial["user_request"]


def test_agent_service_passes_thread_id_to_checkpointed_graph() -> None:
    checkpointer = MemorySaver()
    graph = build_agent_graph(checkpointer=checkpointer)
    threads = ThreadRepository(FakeCollection())
    messages = MessageRepository(FakeCollection())
    runs = RunRepository(FakeCollection(), FakeCollection())
    service = AgentService(
        graph=graph,
        thread_service=ThreadService(threads),
        message_repository=messages,
        run_repository=runs,
        approval_service=ApprovalService(ApprovalRepository(FakeCollection())),
        write_repository=WriteRepository(FakeCollection()),
    )

    result = service.invoke(
        {
            "thread_id": "service-thread",
            "user_id": "user-1",
            "user_request": "Create a conference",
        }
    )
    checkpoint = graph.get_state(
        {"configurable": {"thread_id": "service-thread"}}
    )

    assert result["thread_id"] == "service-thread"
    assert result["__interrupt__"]
    assert checkpoint.next == ("conversation",)  # waiting for the missing details
    assert messages.list_for_thread("service-thread")[0]["role"] == "user"
    assert runs.collection.find({})[0]["status"] == "waiting"


def test_thread_creation_and_retrieval() -> None:
    repository = ThreadRepository(FakeCollection())
    service = ThreadService(repository)

    created = service.create("user-1", event_id="event-1", thread_id="thread-1")

    assert created["thread_id"] == "thread-1"
    assert created["event_id"] == "event-1"
    assert service.get("thread-1", "user-1") == created
    assert service.get("thread-1", "other-user") is None


def test_message_repository_persists_ordered_thread_messages() -> None:
    repository = MessageRepository(FakeCollection())

    saved = repository.create(
        "thread-1",
        "Create a conference",
        "user",
        {"source": "test"},
    )

    assert saved["thread_id"] == "thread-1"
    assert repository.list_for_thread("thread-1")[0]["content"] == (
        "Create a conference"
    )


def test_run_creation_and_update() -> None:
    repository = RunRepository(FakeCollection(), FakeCollection())
    created = repository.create("thread-1", "run-1")

    updated = repository.update(
        "run-1",
        "failed",
        node_trace=["initial"],
        usage={"total_tokens": 12},
        error="test failure",
    )

    assert created["status"] == "running"
    assert updated["status"] == "failed"
    assert updated["node_trace"] == ["initial"]
    assert updated["usage"] == {"total_tokens": 12}
    assert updated["errors"] == ["test failure"]
    assert updated["completed_at"] is not None


def test_approval_snapshot_and_decision_are_persisted() -> None:
    repository = ApprovalRepository(FakeCollection())

    created = repository.create(
        "thread-1",
        "PLAN",
        {"title": "Conference"},
        approval_id="approval-1",
    )
    decided = repository.decide("approval-1", "approved", "user-1")

    assert created["status"] == "pending"
    assert decided["snapshot"] == {"title": "Conference"}
    assert decided["status"] == "approved"
    assert decided["decider"] == "user-1"
    assert decided["decided_at"] is not None


def test_only_one_concurrent_run_can_hold_a_thread_lock() -> None:
    repository = RunRepository(FakeCollection(), FakeCollection())
    barrier = Barrier(2)

    def acquire(run_id: str) -> str:
        barrier.wait()
        try:
            repository.acquire_thread_lock("thread-1", run_id)
            return "acquired"
        except ThreadRunConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(acquire, ("run-1", "run-2")))

    assert sorted(outcomes) == ["acquired", "conflict"]
    owner = next(
        run_id
        for run_id in ("run-1", "run-2")
        if repository.locks_collection.find_one(
            {"_id": "thread-1", "active_run_id": run_id}
        )
    )
    repository.release_thread_lock("thread-1", owner)
    repository.acquire_thread_lock("thread-1", "run-3")


def test_an_abandoned_lock_can_be_taken_over_after_it_expires() -> None:
    locks = FakeCollection()
    runs = RunRepository(FakeCollection(), locks, lock_ttl_seconds=60)
    runs.acquire_thread_lock("t", "crashed-run")
    with pytest.raises(ThreadRunConflictError):
        runs.acquire_thread_lock("t", "next-run")

    locks.documents["t"]["expires_at"] = datetime.now(UTC) - timedelta(seconds=1)
    runs.acquire_thread_lock("t", "next-run")

    assert locks.documents["t"]["active_run_id"] == "next-run"
    runs.release_thread_lock("t", "crashed-run")  # the old run can no longer release it
    assert locks.documents["t"]["active_run_id"] == "next-run"


def test_an_unreachable_database_is_reported_clearly() -> None:
    client = MongoClient("mongodb://127.0.0.1:1", serverSelectionTimeoutMS=200)
    database = client["nothing"]
    service = AgentService(
        graph=build_agent_graph(checkpointer=MemorySaver()),
        thread_service=ThreadService(ThreadRepository(database["threads"])),
        write_repository=WriteRepository(database["writes"]),
    )

    with pytest.raises(PersistenceUnavailableError, match="AGENT_MONGO_URI"):
        service.invoke({"thread_id": "t", "user_id": "u", "user_request": "Hello"})
    client.close()
