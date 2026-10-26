"""Application service for persistent, serialized graph invocations."""

from typing import Any
from uuid import uuid4

from langchain_core.runnables import RunnableConfig

from app.graph.graph import get_agent_graph
from app.graph.state import EventAgentState
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.services.thread_service import ThreadService


class AgentService:
    """Invoke the event-agent graph with persisted thread and run metadata."""

    def __init__(
        self,
        graph: Any | None = None,
        thread_service: ThreadService | None = None,
        message_repository: MessageRepository | None = None,
        run_repository: RunRepository | None = None,
    ) -> None:
        self.graph = graph
        self.thread_service = (
            ThreadService(ThreadRepository())
            if thread_service is None
            else thread_service
        )
        self.message_repository = (
            MessageRepository()
            if message_repository is None
            else message_repository
        )
        self.run_repository = (
            RunRepository() if run_repository is None else run_repository
        )

    def invoke(
        self,
        state: EventAgentState,
        config: RunnableConfig | None = None,
    ) -> EventAgentState:
        """Run one invocation and persist its thread, message, and run state."""
        thread_id = state.get("thread_id") or str(uuid4())
        user_id = state.get("user_id") or "anonymous"
        invocation_state = {**state, "thread_id": thread_id, "user_id": user_id}
        self.thread_service.get_or_create(
            thread_id,
            user_id,
            invocation_state.get("event_id"),
        )

        run_id = str(uuid4())
        self.run_repository.acquire_thread_lock(thread_id, run_id)
        run_created = False
        try:
            self.run_repository.create(thread_id, run_id)
            run_created = True
            content = invocation_state.get("user_request")
            if content:
                self.message_repository.create(thread_id, content, "user")

            invocation_config = dict(config or {})
            configurable = dict(invocation_config.get("configurable", {}))
            configurable["thread_id"] = thread_id
            invocation_config["configurable"] = configurable
            graph = self.graph if self.graph is not None else get_agent_graph()
            result = graph.invoke(invocation_state, config=invocation_config)

            self.run_repository.update(
                run_id,
                "completed",
                node_trace=result.get("node_trace", []),
                usage=result.get("usage", {}),
            )
            self.thread_service.repository.touch(thread_id)
            return result
        except Exception as exc:
            if run_created:
                self.run_repository.update(run_id, "failed", error=str(exc))
            raise
        finally:
            self.run_repository.release_thread_lock(thread_id, run_id)


agent_service = AgentService()
