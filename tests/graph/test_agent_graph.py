from langchain_core.messages import HumanMessage

from app.graph.graph import build_agent_graph
from app.graph.state import EventAgentState
from app.services.agent_service import AgentService


def test_event_agent_state_can_be_constructed() -> None:
    state: EventAgentState = {
        "thread_id": "thread-1",
        "user_id": "user-1",
        "messages": [HumanMessage(content="Create a conference")],
        "user_request": "Create a conference",
        "requirements": {"name": "Conference"},
        "worker_results": {},
        "errors": [],
        "iteration": 0,
        "status": "new",
    }

    assert state["thread_id"] == "thread-1"
    assert state["messages"][0].content == "Create a conference"


def test_root_agent_graph_compiles() -> None:
    graph = build_agent_graph()

    assert graph.get_graph().nodes


def test_root_agent_graph_executes_minimal_invocation() -> None:
    service = AgentService()
    state: EventAgentState = {
        "thread_id": "thread-1",
        "user_id": "user-1",
        "user_request": "Create a conference",
    }

    result = service.invoke(state)

    assert result["thread_id"] == "thread-1"
    assert result["user_request"] == "Create a conference"
