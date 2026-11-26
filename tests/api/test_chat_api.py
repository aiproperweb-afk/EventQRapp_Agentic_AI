
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def plain_chat_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "enable_plain_chat", True)


def test_chat_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "enable_plain_chat", False)
    with patch("app.api.routes.chat.chat_graph.invoke") as mock_invoke:
        response = client.post("/api/chat", json={"message": "Show me every invoice"})

    assert response.status_code == 404
    mock_invoke.assert_not_called()


def test_chat_endpoint_returns_response() -> None:
    with patch(
        "app.api.routes.chat.chat_graph.invoke",
        return_value={"response": "Let's plan your event."},
    ) as mock_invoke:
        response = client.post(
            "/api/chat",
            json={"message": "Help me plan an event"},
        )

    assert response.status_code == 200
    assert response.json() == {
        "response": "Let's plan your event."
    }
    mock_invoke.assert_called_once_with(
        {"message": "Help me plan an event"}
    )


def test_chat_endpoint_rejects_empty_message() -> None:
    response = client.post("/api/chat", json={"message": ""})

    assert response.status_code == 422


def test_chat_endpoint_rejects_missing_message() -> None:
    response = client.post("/api/chat", json={})

    assert response.status_code == 422


def test_chat_endpoint_handles_model_failure() -> None:
    with patch(
        "app.api.routes.chat.chat_graph.invoke",
        side_effect=RuntimeError("internal test error"),
    ):
        response = client.post(
            "/api/chat",
            json={"message": "Hello"},
        )

    assert response.status_code == 502
    assert response.json()["detail"] == (
        "The agent could not generate a response."
    )
