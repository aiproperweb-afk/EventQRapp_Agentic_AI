"""Tests for ElevenLabs text-to-speech endpoint."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.routes import tts as tts_route
from app.main import app
from tests.api.harness import Harness


@pytest.fixture(autouse=True)
def voice_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Voice is off by default; these tests cover how it behaves when switched on."""
    monkeypatch.setattr(tts_route, "voice_enabled", lambda: True)


def test_tts_requires_auth(api: Harness) -> None:
    res = TestClient(app).post("/api/agent/tts", json={"text": "Hello"})
    assert res.status_code == 401


def test_tts_returns_503_when_unconfigured(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tts_route,
        "get_settings",
        lambda: SimpleNamespace(elevenlabs_api_key=None, elevenlabs_voice_id="v1", elevenlabs_model_id="eleven_flash_v2_5"),
    )
    res = TestClient(app).post(
        "/api/agent/tts",
        headers={"Authorization": "Bearer organizer-token"},
        json={"text": "Hello there"},
    )
    assert res.status_code == 503


def test_tts_synthesizes_audio(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class FakeResponse:
        status_code = 200
        content = b"ID3-MP3-BYTES"
        text = ""

    class FakeAsyncClient:
        def __init__(self, timeout: float) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, headers: dict, json: dict):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr(
        tts_route,
        "get_settings",
        lambda: SimpleNamespace(
            elevenlabs_api_key=SecretStr("el-test-key"),
            elevenlabs_voice_id="voice123",
            elevenlabs_model_id="eleven_flash_v2_5",
        ),
    )
    monkeypatch.setattr(tts_route.httpx, "AsyncClient", FakeAsyncClient)

    res = TestClient(app).post(
        "/api/agent/tts",
        headers={"Authorization": "Bearer organizer-token"},
        json={"text": "**Hi!** Welcome to `EventQRApp`."},
    )
    assert res.status_code == 200
    assert res.headers["content-type"] == "audio/mpeg"
    assert res.content == b"ID3-MP3-BYTES"
    assert captured["url"] == "https://api.elevenlabs.io/v1/text-to-speech/voice123"
    assert captured["headers"]["xi-api-key"] == "el-test-key"
    assert captured["json"]["text"] == "Hi! Welcome to EventQRApp."
