"""Live voice-to-text WebSocket endpoint backed by Gemini Live (`gemini-3.5-transcribe-live`)."""

import asyncio
import json
import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from google import genai
from google.genai import types

from app.api.deps import backend_transport
from app.core.config import get_settings, voice_enabled
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.user import get_current_user

router = APIRouter(prefix="/agent", tags=["Agent"])
logger = logging.getLogger("app.transcribe")

_ALLOWED_ROLES = ("ADMIN", "ORGANIZER")
_PCM_MIME = "audio/pcm;rate=16000"
_TRANSCRIBE_INSTRUCTION = (
    "You are a verbatim multilingual speech-to-text transcriber. Speakers are mostly in India and mostly use English, Hindi and Bengali "
    "(including Hinglish and Banglish), but may use any language. "
    "Transcribe exactly what is spoken in the original language and its own script: Devanagari for Hindi, Bengali script for Bengali, and "
    "likewise for other languages. Use Latin script for English words, alphanumeric codes (e.g. G7, AG4), email addresses, and numbers. "
    "Never write Bengali speech in Devanagari/Hindi script, and never write Hindi speech in Bengali script. "
    "Output only the spoken words verbatim without commentary, translation, or answers."
)


def _allowed_origin(origin: str | None) -> bool:
    if not origin:
        return True
    allowed = {o.strip().rstrip("/") for o in get_settings().cors_origins.split(",") if o.strip()}
    return origin.rstrip("/") in allowed


def _extract_token(websocket: WebSocket) -> str:
    query_token = (websocket.query_params.get("token") or "").strip()
    if query_token:
        return query_token
    auth = (websocket.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _extract_server_text(server_content: types.LiveServerContent) -> list[tuple[str, str]]:
    """Return [(kind, text), ...] from a LiveServerContent message."""
    out: list[tuple[str, str]] = []
    if server_content.interim_input_transcription and server_content.interim_input_transcription.text:
        out.append(("interim", server_content.interim_input_transcription.text))
    if server_content.input_transcription and server_content.input_transcription.text:
        out.append(("final", server_content.input_transcription.text))
    if server_content.model_turn and server_content.model_turn.parts:
        joined = "".join(part.text for part in server_content.model_turn.parts if getattr(part, "text", None))
        if joined:
            out.append(("final", joined))
    return out


@router.websocket("/transcribe/live")
async def live_transcribe(
    websocket: WebSocket,
    transport: Annotated[httpx.BaseTransport | None, Depends(backend_transport)],
) -> None:
    if not voice_enabled():
        await websocket.close(code=4403, reason="Voice is turned off.")
        return

    if not _allowed_origin(websocket.headers.get("origin")):
        await websocket.close(code=4403, reason="Origin not allowed")
        return

    token = _extract_token(websocket)
    if not token:
        await websocket.close(code=4401, reason="Sign in to use voice transcription.")
        return

    try:
        user = await asyncio.to_thread(get_current_user, BackendClient(token, transport=transport))
    except BackendError:
        await websocket.close(code=4401, reason="Your sign-in is no longer valid.")
        return

    if user.role not in _ALLOWED_ROLES:
        await websocket.close(code=4403, reason="Not permitted.")
        return

    settings = get_settings()
    api_key = settings.production_llm_api_key.get_secret_value().strip() if settings.production_llm_api_key else ""
    if not api_key:
        await websocket.accept()
        await websocket.send_json({"type": "error", "message": "Voice transcription is not configured on the server."})
        await websocket.close(code=4503)
        return

    await websocket.accept()

    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    config = types.LiveConnectConfig(
        response_modalities=["TEXT"],
        system_instruction=types.Content(parts=[types.Part.from_text(text=_TRANSCRIBE_INSTRUCTION)]),
    )

    try:
        async with client.aio.live.connect(model=settings.transcribe_model, config=config) as session:
            await websocket.send_json({"type": "ready"})

            async def forward_audio() -> None:
                while True:
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        break
                    chunk = message.get("bytes")
                    if chunk:
                        await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type=_PCM_MIME))
                        continue
                    raw_text = message.get("text")
                    if raw_text:
                        try:
                            payload = json.loads(raw_text)
                            if payload.get("type") == "stop":
                                break
                        except json.JSONDecodeError:
                            pass

            async def forward_transcripts() -> None:
                async for message in session.receive():
                    server_content = getattr(message, "server_content", None)
                    if not server_content:
                        continue
                    for kind, text in _extract_server_text(server_content):
                        await websocket.send_json({"type": kind, "text": text})

            tasks = [
                asyncio.create_task(forward_audio()),
                asyncio.create_task(forward_transcripts()),
            ]
            _, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("live_transcribe_error (model=%s): %s", settings.transcribe_model, exc)
        try:
            await websocket.send_json({"type": "error", "message": f"Live voice transcription failed ({settings.transcribe_model}): {exc}"})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
