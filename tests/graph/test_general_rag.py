"""Tests for Lumi's EventQRApp-grounded general RAG + LLM replies."""

from types import SimpleNamespace

from app.graph.conversation.general_rag import answer_general_query
from app.schemas.tools import CurrentUser


def test_answer_general_query_includes_masked_events_and_categories() -> None:
    seen: list[object] = []

    class FakeClient:
        def get(self, path: str, params=None):
            if path == "/api/v1/events":
                return [
                    {
                        "_id": "6b1146c1ef92e909be10f54a",
                        "title": "Soil Summit",
                        "status": "UPCOMING",
                        "location": {"address": "Pune"},
                        "startDate": "2031-03-02T10:00:00Z",
                        "invitationType": "DIGITAL",
                    }
                ]
            if path == "/api/v1/categories":
                return [{"_id": "c1", "name": "Conference", "subcategories": []}]
            return []

    class FakeModel:
        def invoke(self, messages):
            seen.extend(messages)
            return SimpleNamespace(content="Hi! I'm Lumi. Your upcoming event Soil Summit (EVT_F54A) is in Pune.")

    platform = SimpleNamespace(
        client=FakeClient(),
        user=CurrentUser(user_id="u1", role="ORGANIZER", fullName="Asha"),
        categories=lambda: [SimpleNamespace(name="Conference")],
    )
    reply = answer_general_query({"user_request": "Hello!", "history": []}, platform, FakeModel())

    assert reply == "Hi! I'm Lumi. Your upcoming event Soil Summit (EVT_F54A) is in Pune."
    system_msg = seen[0].content
    assert "EVT_F54A" in system_msg
    assert "6b1146c1ef92e909be10f54a" not in system_msg
    assert "Conference" in system_msg
