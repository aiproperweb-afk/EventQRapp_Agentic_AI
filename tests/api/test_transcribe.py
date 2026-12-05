"""Tests for live voice-to-text WebSocket transcription."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.websockets import WebSocketDisconnect

from app.api.routes import transcribe as transcribe_route
from app.main import app
from tests.api.harness import Harness


@pytest.fixture(autouse=True)
def voice_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Voice is off by default; these tests cover how it behaves when switched on."""
    monkeypatch.setattr(transcribe_route, "voice_enabled", lambda: True)


def test_transcribe_requires_token(api: Harness) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with TestClient(app).websocket_connect("/api/agent/transcribe/live"):
            pass
    assert exc.value.code == 4401


def test_transcribe_rejects_disallowed_origin(api: Harness) -> None:
    with pytest.raises(WebSocketDisconnect) as exc:
        with TestClient(app).websocket_connect(
            "/api/agent/transcribe/live?token=organizer-token",
            headers={"origin": "https://evil.example.com"},
        ):
            pass
    assert exc.value.code == 4403


def test_transcribe_reports_missing_api_key(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        transcribe_route,
        "get_settings",
        lambda: SimpleNamespace(cors_origins="http://localhost:3000", production_llm_api_key=None, transcribe_model="gemini-3.5-transcribe-live"),
    )
    with TestClient(app).websocket_connect("/api/agent/transcribe/live?token=organizer-token") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert "not configured" in msg["message"]


def test_transcribe_streams_audio_and_transcripts(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    sent_audio: list[tuple[bytes, str]] = []
    seen_models: list[str] = []

    class FakeSession:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[object] = asyncio.Queue()

        async def send_realtime_input(self, *, audio) -> None:
            sent_audio.append((audio.data, audio.mime_type))
            await self._queue.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interim_input_transcription=SimpleNamespace(text="Host a"),
                        input_transcription=None,
                        model_turn=None,
                    )
                )
            )
            await self._queue.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interim_input_transcription=None,
                        input_transcription=SimpleNamespace(text="Host a summit"),
                        model_turn=None,
                    )
                )
            )

        async def receive(self):
            while True:
                yield await self._queue.get()

    class FakeClient:
        def __init__(self, api_key: str, http_options=None) -> None:
            assert api_key == "test-google-key"
            self.aio = self
            self.live = self

        @asynccontextmanager
        async def connect(self, *, model: str, config):
            seen_models.append(model)
            assert config.response_modalities == ["TEXT"]
            yield FakeSession()

    monkeypatch.setattr(
        transcribe_route,
        "get_settings",
        lambda: SimpleNamespace(
            cors_origins="http://localhost:3000",
            production_llm_api_key=SecretStr("test-google-key"),
            transcribe_model="gemini-3.5-transcribe-live",
        ),
    )
    monkeypatch.setattr(transcribe_route.genai, "Client", FakeClient)

    with TestClient(app).websocket_connect("/api/agent/transcribe/live?token=organizer-token") as ws:
        assert ws.receive_json() == {"type": "ready"}
        ws.send_bytes(b"\x00\x01\x02\x03")
        assert ws.receive_json() == {"type": "interim", "text": "Host a"}
        assert ws.receive_json() == {"type": "final", "text": "Host a summit"}
        ws.send_json({"type": "stop"})

    assert seen_models == ["gemini-3.5-transcribe-live"]
    assert sent_audio == [(b"\x00\x01\x02\x03", "audio/pcm;rate=16000")]
