
from functools import lru_cache

from langchain_ollama import ChatOllama
from langchain_core.language_models import BaseChatModel

from app.core.config import get_settings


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

    # Keep this guard if additional providers are introduced later.
    raise ValueError(
        f"Unsupported LLM provider: {settings.llm_provider}"
    )
