
from functools import lru_cache

from langchain_core.language_models import BaseChatModel
from langchain_ollama import ChatOllama

from app.core.config import get_settings

_OLLAMA_DEFAULT = "gemma2:2b"


def _google(settings) -> BaseChatModel:
    """Google AI (Gemini) through its API key. What is sent is only what the rules already cleaned: sensitive details are removed from a
    message before any model sees it (app/services/privacy.py), and the model never receives a token, a price or the platform's data."""
    if settings.production_llm_api_key is None:
        raise ValueError("AGENT_PRODUCTION_LLM_API_KEY is not set: it is needed for the \"google\" provider.")
    if settings.llm_model == _OLLAMA_DEFAULT:
        raise ValueError("Set AGENT_LLM_MODEL to the Google model to use: the default is a local Ollama model.")
    from langchain_google_genai import (
        ChatGoogleGenerativeAI,  # imported here so the service runs without the package until it is used
    )

    return ChatGoogleGenerativeAI(
        model=settings.llm_model,
        google_api_key=settings.production_llm_api_key,
        temperature=settings.llm_temperature,
        timeout=settings.llm_timeout_seconds,
        max_retries=1,
    )


@lru_cache(maxsize=1)
def get_chat_model() -> BaseChatModel:
    """Return the configured chat model for the agent workflow."""
    settings = get_settings()

    if settings.llm_provider == "ollama":
        return ChatOllama(
            model=settings.llm_model,
            base_url=str(settings.llm_base_url).rstrip("/"),
            temperature=settings.llm_temperature,
            client_kwargs={
                "timeout": settings.llm_timeout_seconds,
            },
        )

    if settings.llm_provider == "google":
        return _google(settings)

    # Keep this guard if additional providers are introduced later.
    raise ValueError(
        f"Unsupported LLM provider: {settings.llm_provider}"
    )
