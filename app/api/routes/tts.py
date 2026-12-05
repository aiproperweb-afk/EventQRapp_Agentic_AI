"""Text-to-speech endpoint backed by ElevenLabs for text-to-voice and voice-to-voice replies."""

import logging
import re
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.deps import SignedIn, signed_in
from app.core.config import get_settings, voice_enabled

router = APIRouter(prefix="/agent", tags=["Agent"])
logger = logging.getLogger("app.tts")

_ELEVENLABS_BASE = "https://api.elevenlabs.io/v1/text-to-speech"
_FALLBACK_PREMADE_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"  # Sarah (premade voice allowed on ElevenLabs free tier)
_MARKDOWN_RE = re.compile(r"[*`#]+")


class TtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2500)


def _clean_for_speech(text: str) -> str:
    cleaned = _MARKDOWN_RE.sub("", text)
    return re.sub(r"\s+", " ", cleaned).strip()


@router.post("/tts")
async def synthesize_speech(
    body: TtsRequest,
    _: Annotated[SignedIn, Depends(signed_in)],
) -> Response:
    if not voice_enabled():
        raise HTTPException(404, "Voice is turned off.")
    settings = get_settings()
    api_key = settings.elevenlabs_api_key.get_secret_value().strip() if settings.elevenlabs_api_key else ""
    if not api_key:
        raise HTTPException(503, "Voice replies are not configured on the server.")

    spoken_text = _clean_for_speech(body.text)
    if not spoken_text:
        raise HTTPException(422, "Nothing to speak.")

    url = f"{_ELEVENLABS_BASE}/{settings.elevenlabs_voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload = {
        "text": spoken_text,
        "model_id": settings.elevenlabs_model_id,
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if (
                resp.status_code in (400, 402, 403)
                and settings.elevenlabs_voice_id != _FALLBACK_PREMADE_VOICE_ID
                and "library voices" in resp.text.lower()
            ):
                logger.info("elevenlabs_library_voice_fallback")
                resp = await client.post(
                    f"{_ELEVENLABS_BASE}/{_FALLBACK_PREMADE_VOICE_ID}",
                    headers=headers,
                    json=payload,
                )
    except httpx.HTTPError as exc:
        logger.warning("elevenlabs_http_error: %s", exc)
        raise HTTPException(503, "Could not reach the voice service right now.") from None

    if resp.status_code == 401:
        raise HTTPException(503, "Voice service credentials are invalid.")
    if resp.status_code == 429:
        raise HTTPException(429, "Voice service rate limit reached. Please wait a moment.")
    if resp.status_code >= 400:
        logger.warning("elevenlabs_status_%s: %s", resp.status_code, resp.text[:200])
        detail = None
        try:
            body_json = resp.json()
            detail = (body_json.get("detail") or {}).get("message") if isinstance(body_json.get("detail"), dict) else body_json.get("detail")
        except Exception:
            pass
        raise HTTPException(502, detail or f"Voice generation failed (HTTP {resp.status_code}).")

    return Response(content=resp.content, media_type="audio/mpeg")
