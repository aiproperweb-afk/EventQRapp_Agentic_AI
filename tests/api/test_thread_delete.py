"""Tests for deleting saved assistant conversations."""

from fastapi.testclient import TestClient

from app.main import app
from tests.api.harness import Harness


def test_delete_thread_removes_owned_conversation(api: Harness) -> None:
    client = TestClient(app)
    headers = {"Authorization": "Bearer organizer-token"}
    started = client.post("/api/agent/threads", headers=headers, json={"message": "Plan a conference"})
    assert started.status_code == 201
    thread_id = started.json()["thread_id"]

    assert any(t["thread_id"] == thread_id for t in client.get("/api/agent/threads", headers=headers).json())

    deleted = client.delete(f"/api/agent/threads/{thread_id}", headers=headers)
    assert deleted.status_code == 204

    assert all(t["thread_id"] != thread_id for t in client.get("/api/agent/threads", headers=headers).json())
    assert client.get(f"/api/agent/threads/{thread_id}", headers=headers).status_code == 404
    assert client.delete(f"/api/agent/threads/{thread_id}", headers=headers).status_code == 404


def test_delete_thread_requires_auth(api: Harness) -> None:
    res = TestClient(app).delete("/api/agent/threads/12345678-1234-1234-1234-123456789012")
    assert res.status_code == 401


def test_rename_thread_updates_title(api: Harness) -> None:
    client = TestClient(app)
    headers = {"Authorization": "Bearer organizer-token"}
    started = client.post("/api/agent/threads", headers=headers, json={"message": "Plan a conference"})
    assert started.status_code == 201
    thread_id = started.json()["thread_id"]

    renamed = client.patch(f"/api/agent/threads/{thread_id}", headers=headers, json={"title": "Annual Tech Summit"})
    assert renamed.status_code == 200
    assert renamed.json() == {"thread_id": thread_id, "title": "Annual Tech Summit"}

    listed = client.get("/api/agent/threads", headers=headers).json()
    match = next(t for t in listed if t["thread_id"] == thread_id)
    assert match["title"] == "Annual Tech Summit"

    assert client.patch(f"/api/agent/threads/{thread_id}", headers=headers, json={"title": "   "}).status_code == 422
