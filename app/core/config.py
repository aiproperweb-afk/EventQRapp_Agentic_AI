
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration for the LGPSM agent service."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="AGENT_",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "LGPSM Agent Service"
    app_version: str = "0.1.0"

    # LLM provider configuration
    llm_provider: Literal["ollama", "google"] = "ollama"
    llm_model: str = "gemma2:2b"
    llm_base_url: AnyHttpUrl = "http://localhost:11434"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=120.0, gt=0, le=600)

    # The key of the production provider (Google AI, provider "google"). Never put a real key in source control: set it in the host's
    # environment. With provider "google" the model name has to be given too (AGENT_LLM_MODEL), because the default is an Ollama model.
    production_llm_api_key: SecretStr | None = None
    transcribe_model: str = "gemini-3.5-transcribe-live"

    # Voice (voice-to-text, spoken replies, voice-to-voice) is switched off: LGPSM takes typed messages only. The settings below are
    # used only when it is on, which also needs the website built with NEXT_PUBLIC_LUMI_VOICE=on.
    enable_voice: bool = False

    # ElevenLabs Text-to-Speech (optional; used for text-to-voice and voice-to-voice replies)
    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str = "EXAVITQu4vr4xnSDxMaL"  # Sarah
    elevenlabs_model_id: str = "eleven_flash_v2_5"

    # Existing LGPSM Node.js backend
    lgpsm_backend_base_url: AnyHttpUrl = (
        "https://lgpsm-backend-vzuz.onrender.com"
    )
    backend_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        le=60,
    )

    # Web and app addresses allowed to call this service from a browser (comma separated). Nothing else may.
    cors_origins: str = "http://localhost:3000"

    # Logs, and how long what people wrote is kept. Threads, approvals and the records of what was created are kept: they are the
    # proof of what was approved and made. Only the messages (what was typed and said) expire.
    log_level: str = "INFO"
    message_retention_days: int = Field(default=90, ge=1, le=3650)

    # How often one person may use the assistant (counted in this process; a second process counts separately)
    messages_per_minute: int = Field(default=20, ge=1, le=600)
    new_conversations_per_hour: int = Field(default=15, ge=1, le=600)

    # The old plain model chat (POST /api/chat) answers anything and has no sign-in, so it is off. Local development only.
    enable_plain_chat: bool = False

    # MongoDB persistence
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_database_name: str = "lgpsm_agent"
    mongo_server_selection_timeout_ms: int = Field(default=5000, ge=100, le=60000)
    # how long a run may hold its thread before another may take over (a crashed process must not block a thread for ever);
    # it has to be longer than the slowest run, which with a local model is several model calls
    thread_lock_ttl_seconds: int = Field(default=900, ge=30, le=86400)

    # The platform's time zone, and the name of the one session of a single-session event. Event details have no defaults: they are asked
    default_time_zone: str = "Asia/Kolkata"
    default_session_name: str = Field(default="Entry Session", min_length=1, max_length=100)

    # The platform's usual price per guest and GST, used (and labelled as assumed) only when the backend cannot say.
    # The administrator sets them in LGPSM; they are never taken from the user or the model.
    default_rate_per_invitee: Decimal = Field(default=Decimal(3), ge=0, le=20)
    default_gst_percent: Decimal = Field(default=Decimal(18), ge=0, le=50)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""
    return Settings()


def voice_enabled() -> bool:
    """Whether the voice endpoints answer."""
    return get_settings().enable_voice
