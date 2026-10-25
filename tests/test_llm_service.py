
from langchain_ollama import ChatOllama

from app.services.llm import get_chat_model


def test_get_chat_model_returns_configured_ollama_model() -> None:
    get_chat_model.cache_clear()

    model = get_chat_model()

    assert isinstance(model, ChatOllama)
    assert model.model == "gemma2:2b"
    assert str(model.base_url).rstrip("/") == "http://localhost:11434"


def test_get_chat_model_returns_cached_instance() -> None:
    get_chat_model.cache_clear()

    first = get_chat_model()
    second = get_chat_model()

    assert first is second

    get_chat_model.cache_clear()
