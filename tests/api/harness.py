"""The agent API wired to in-memory storage and the stand-in backend."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.graph.graph import build_agent_graph
from app.main import app
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.thread_service import ThreadService
from tests.fake_backend import FakeBackend
from tests.persistence.fakes import FakeCollection

WHO_AND_WHERE = "Create a Conference called Soil Summit in Pune on 2031-03-02 for 80 guests, hosted by Soil Trust, contact 9876543210"
HOW = "from 10am to 5pm, digital invitations, one session, no description, no food preference"
# every detail the assistant would otherwise ask for
COMPLETE = f"{WHO_AND_WHERE}, {HOW}, no RSVP"
# answers for whatever a shorter request leaves open
ANSWERS = {
    "title": "Soil Summit", "date": "2031-03-02", "start_time": "10:00", "end_time": "17:00", "location": "Pune",
    "host_name": "Soil Trust", "contact_number": "9876543210", "invitation_type": "DIGITAL", "rsvp": "no", "food": "no",
    "session_choice": "SINGLE", "expected_guests": "SKIP", "description": "NONE",
}


class Harness:
    def __init__(self) -> None:
        self.backend = FakeBackend()
        self.checkpoints = MemorySaver()
        self.threads, self.messages, self.runs, self.locks = FakeCollection(), FakeCollection(), FakeCollection(), FakeCollection()
        self.approvals, self.writes = FakeCollection(), FakeCollection()
        # the stand-in takes writes only once the user has approved a plan: anything earlier fails the test
        self.backend.accepts_writes = lambda: any(r["status"] == "approved" for r in self.approvals.documents.values())
        self.service = AgentService(
            graph=build_agent_graph(checkpointer=self.checkpoints),
            thread_service=ThreadService(ThreadRepository(self.threads)),
            message_repository=MessageRepository(self.messages),
            run_repository=RunRepository(self.runs, self.locks, lock_ttl_seconds=60),
            approval_service=ApprovalService(ApprovalRepository(self.approvals)),
            write_repository=WriteRepository(self.writes),
        )
        self.client = TestClient(app)

    def send(self, message: str, token: str = "organizer-token", thread: str | None = None, **body: str):
        path = f"/api/agent/threads/{thread}/messages" if thread else "/api/agent/threads"
        return self.client.post(path, json={"message": message, **body}, headers={"Authorization": f"Bearer {token}"})

    def answer(self, thread: str, token: str = "organizer-token", message: str | None = None, **answers: str):
        body = {"answers": answers, **({"message": message} if message else {})}
        return self.client.post(f"/api/agent/threads/{thread}/messages", json=body, headers={"Authorization": f"Bearer {token}"})

    def finish(self, body: dict, token: str = "organizer-token") -> dict:
        """Answer the questions still open (from ANSWERS) until the assistant stops asking or asks something else."""
        for _ in range(10):
            asked = [q["id"] for q in body.get("questions", [])]
            if body["status"] != "needs_input" or not asked or any(name not in ANSWERS for name in asked):
                return body
            body = self.answer(body["thread_id"], token, **{name: ANSWERS[name] for name in asked}).json()
        return body

    def read(self, thread: str, token: str = "organizer-token"):
        return self.client.get(f"/api/agent/threads/{thread}", headers={"Authorization": f"Bearer {token}"})
