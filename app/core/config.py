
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

    # MongoDB persistence
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_database_name: str = "lgpsm_agent"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""
    return Settings()
