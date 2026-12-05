"""Voice is switched off unless AGENT_ENABLE_VOICE says otherwise."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.config import Settings
from app.main import app
from tests.api.harness import Harness


def test_voice_is_off_by_default() -> None:
    assert Settings.model_fields["enable_voice"].default is False


def test_speech_is_refused(api: Harness) -> None:
    res = TestClient(app).post("/api/agent/tts", headers={"Authorization": "Bearer organizer-token"}, json={"text": "Hello"})
    assert res.status_code == 404


def test_live_transcription_is_refused(api: Harness) -> None:
    with pytest.raises(WebSocketDisconnect) as exc, TestClient(app).websocket_connect("/api/agent/transcribe/live?token=organizer-token"):
        pass
    assert exc.value.code == 4403
