"""The agent API wired to in-memory storage and the stand-in backend."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.graph.graph import build_agent_graph
from app.main import app
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.services.agent_service import AgentService
from app.services.thread_service import ThreadService
from tests.fake_backend import FakeBackend
from tests.persistence.fakes import FakeCollection

COMPLETE = "Create a Conference called Soil Summit in Pune on 2031-03-02 for 80 guests, hosted by Soil Trust, contact 9876543210"


class Harness:
    def __init__(self) -> None:
        self.backend = FakeBackend()
        self.checkpoints = MemorySaver()
        self.threads, self.messages, self.runs, self.locks = FakeCollection(), FakeCollection(), FakeCollection(), FakeCollection()
        self.service = AgentService(
            graph=build_agent_graph(checkpointer=self.checkpoints),
            thread_service=ThreadService(ThreadRepository(self.threads)),
            message_repository=MessageRepository(self.messages),
            run_repository=RunRepository(self.runs, self.locks, lock_ttl_seconds=60),
        )
        self.client = TestClient(app)

    def send(self, message: str, token: str = "organizer-token", thread: str | None = None, **body: str):
        path = f"/api/agent/threads/{thread}/messages" if thread else "/api/agent/threads"
        return self.client.post(path, json={"message": message, **body}, headers={"Authorization": f"Bearer {token}"})

    def read(self, thread: str, token: str = "organizer-token"):
        return self.client.get(f"/api/agent/threads/{thread}", headers={"Authorization": f"Bearer {token}"})
