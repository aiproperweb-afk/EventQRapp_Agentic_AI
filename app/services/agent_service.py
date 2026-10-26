"""Application service for invoking the root event-agent graph."""

from langchain_core.runnables import RunnableConfig

from app.graph.graph import agent_graph
from app.graph.state import EventAgentState


class AgentService:
    """Invoke the event-agent graph without coupling it to an HTTP layer."""

    def invoke(
        self,
        state: EventAgentState,
        config: RunnableConfig | None = None,
    ) -> EventAgentState:
        """Run one graph invocation and return its resulting state."""
        return agent_graph.invoke(state, config=config)


agent_service = AgentService()
