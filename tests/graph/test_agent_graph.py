"""The root graph: conversation, then planning, resumable across turns."""

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from app.graph.graph import build_agent_graph
from app.graph.state import EventAgentState, merge_worker_results
from app.persistence.approval_repository import ApprovalRepository
from app.persistence.message_repository import MessageRepository
from app.persistence.run_repository import RunRepository
from app.persistence.thread_repository import ThreadRepository
from app.persistence.write_repository import WriteRepository
from app.services.agent_service import AgentService
from app.services.approval_service import ApprovalService
from app.services.thread_service import ThreadService
from tests.persistence.fakes import FakeCollection

HOW = "from 10am to 5pm, digital invitations, no RSVP, no food preference, one session"
COMPLETE = f"Create a Conference called PyCon India on 2031-12-15 in Hyderabad for 1200 attendees, hosted by Python India, contact 9876543210, {HOW}, no description"


def make_service() -> AgentService:
    return AgentService(
        graph=build_agent_graph(checkpointer=MemorySaver()),
        thread_service=ThreadService(ThreadRepository(FakeCollection())),
        message_repository=MessageRepository(FakeCollection()),
        run_repository=RunRepository(FakeCollection(), FakeCollection(), lock_ttl_seconds=60),
        approval_service=ApprovalService(ApprovalRepository(FakeCollection())),
        write_repository=WriteRepository(FakeCollection()),
    )


def turn(service: AgentService, text: str, thread: str = "thread-1", user: str = "user-1") -> dict:
    return service.invoke({"thread_id": thread, "user_id": user, "user_request": text})


def runs(service: AgentService) -> list[dict]:
    return sorted(service.run_repository.collection.find({}), key=lambda r: r["created_at"])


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


def test_root_agent_graph_compiles_with_both_subgraphs() -> None:
    nodes = build_agent_graph(checkpointer=MemorySaver()).get_graph().nodes

    assert {"conversation", "planning"} <= set(nodes)


def test_complete_request_goes_through_conversation_and_planning() -> None:
    result = turn(make_service(), COMPLETE)

    assert result["status"] == "awaiting_approval"
    assert result["event_plan"]["title"] == "PyCon India"
    assert result["node_trace"] == [
        "load_thread", "check_policy", "detect_intent", "extract_requirements", "match_platform", "suggest_description", "suggest_sessions",
        "completeness_check", "planning_placeholder", "receive_requirements", "read_platform", "validate_requirements", "draft_plan",
        "validate_plan", "open_approval",
    ]


def test_clarification_pauses_then_the_next_message_continues_the_same_workflow() -> None:
    service = make_service()

    first = turn(service, f"Host an AI Summit in Goa for 90 guests, {HOW}, no description")
    second = turn(service, "28 November 2031, hosted by Goa Tech, contact 9876543210")

    assert first["__interrupt__"][0].value["missing_fields"] == ["date", "host_name", "contact_number"]
    assert [q["id"] for q in first["__interrupt__"][0].value["questions"]] == ["date", "host_name", "contact_number"]
    # a paused turn still says where it stands
    assert (first["status"], first["intent"], first["requirements"]["location"]) == ("needs_input", "CREATE_EVENT", "Goa")
    assert runs(service)[0]["node_trace"][-1] == "completeness_check"
    assert second["status"] == "awaiting_approval"
    assert second["event_plan"]["location"] == {"name": "Goa"}
    # one workflow: it did not start over, and no step is recorded twice by the subgraph hand-over
    assert second["node_trace"].count("load_thread") == 1
    assert second["node_trace"].count("detect_intent") == 1
    assert [r["status"] for r in runs(service)] == ["waiting", "waiting"]  # now waiting for the decision on the plan
    assert runs(service)[1]["node_trace"][-1] == "open_approval"
    # each run records only its own steps
    assert runs(service)[1]["node_trace"][0] == "ask_user" and "detect_intent" not in runs(service)[1]["node_trace"]
    assert [m["role"] for m in service.message_repository.list_for_thread("thread-1")] == ["user", "assistant", "user", "assistant"]


def test_errors_are_recorded_once_and_a_new_request_starts_fresh() -> None:
    service = make_service()

    first = turn(service, COMPLETE)
    reject = first["__interrupt__"][0].value["questions"][0]["options"][2]["value"]
    assert service.invoke({"thread_id": "thread-1", "user_id": "user-1"}, answers={"approval": reject})["status"] == "rejected"
    second = turn(service, f"Plan a Workshop called Soil Day in Pune on 2031-03-02 for 20 guests, hosted by Soil Trust, contact 9000000001, {HOW}, no description")

    # the offline model fails twice for the requirements in each run
    assert len(first["errors"]) == 2
    assert len(second["errors"]) == 4
    assert second["requirements"]["title"] == "Soil Day"
    assert second["requirements"]["location"] == "Pune"
    assert second["event_plan"]["title"] == "Soil Day"


@pytest.mark.parametrize("text", ["What can you do?", "Update the venue of my event", "Add a speaker session to the event"])
def test_other_intents_never_reach_planning(text: str) -> None:
    result = turn(make_service(), text)

    assert "receive_requirements" not in result["node_trace"]
    assert result.get("event_plan") is None


def test_another_user_cannot_continue_a_thread() -> None:
    service = make_service()
    turn(service, "Host an AI Summit in Goa")

    with pytest.raises(PermissionError):
        turn(service, "28 November 2031", user="someone-else")


def test_an_authenticated_user_is_required() -> None:
    with pytest.raises(ValueError, match="user_id"):
        make_service().invoke({"thread_id": "t", "user_request": COMPLETE})


def test_conflicting_worker_results_are_refused() -> None:
    assert merge_worker_results({"a": 1}, {"b": 2}) == {"a": 1, "b": 2}
    assert merge_worker_results({"a": 1}, {"a": 1}) == {"a": 1}
    assert merge_worker_results({"a": 1}, None) == {}
    with pytest.raises(ValueError, match="Conflicting"):
        merge_worker_results({"a": 1}, {"a": 2})
