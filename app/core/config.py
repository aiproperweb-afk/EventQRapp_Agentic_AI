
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
    llm_provider: Literal["ollama"] = "ollama"
    llm_model: str = "gemma2:2b"
    llm_base_url: AnyHttpUrl = "http://localhost:11434"
    llm_temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    llm_timeout_seconds: float = Field(default=120.0, gt=0, le=600)

    # Reserved for a future production provider integration.
    # Do not put real API keys in source control.
    production_llm_api_key: SecretStr | None = None

    # Existing LGPSM Node.js backend
    lgpsm_backend_base_url: AnyHttpUrl = (
        "https://lgpsm-backend-vzuz.onrender.com"
    )
    backend_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        le=60,
    )

    # The old plain model chat (POST /api/chat) answers anything and has no sign-in, so it is off. Local development only.
    enable_plain_chat: bool = False

    # MongoDB persistence
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_database_name: str = "lgpsm_agent"
    mongo_server_selection_timeout_ms: int = Field(default=5000, ge=100, le=60000)
    # how long a run may hold its thread before another may take over (a crashed process must not block a thread for ever);
    # it has to be longer than the slowest run, which with a local model is several model calls
    thread_lock_ttl_seconds: int = Field(default=900, ge=30, le=86400)

    # Planning defaults, always shown to the user as suggestions
    default_time_zone: str = "Asia/Kolkata"
    default_start_time: str = Field(default="10:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    default_end_time: str = Field(default="17:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    default_session_name: str = Field(default="Entry Session", min_length=1, max_length=100)

    # The platform's usual price per invitation and GST, used (and labelled as assumed) only when the backend cannot say.
    # The administrator sets them in LGPSM; they are never taken from the user or the model.
    default_rate_per_invitee: Decimal = Field(default=Decimal(3), ge=0, le=20)
    default_gst_percent: Decimal = Field(default=Decimal(18), ge=0, le=50)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""
    return Settings()
