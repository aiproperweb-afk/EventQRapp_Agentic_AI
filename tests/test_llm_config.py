
import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_llm_configuration() -> None:
    settings = Settings(_env_file=None)

    assert settings.llm_provider == "ollama"
    assert settings.llm_model == "gemma2:2b"
    assert str(settings.llm_base_url) == "http://localhost:11434/"
    assert settings.llm_temperature == 0.0
    assert settings.llm_timeout_seconds == 120.0
    assert settings.production_llm_api_key is None


def test_llm_configuration_can_be_overridden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_LLM_MODEL", "gemma2:2b")
    monkeypatch.setenv(
        "AGENT_LLM_BASE_URL",
        "http://127.0.0.1:11434",
    )
    monkeypatch.setenv("AGENT_LLM_TIMEOUT_SECONDS", "180")

    settings = Settings(_env_file=None)

    assert settings.llm_model == "gemma2:2b"
    assert str(settings.llm_base_url) == "http://127.0.0.1:11434/"
    assert settings.llm_timeout_seconds == 180.0


@pytest.mark.parametrize("temperature", ["-0.1", "2.1"])
def test_invalid_llm_temperature_is_rejected(
    temperature: str,
) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            llm_temperature=float(temperature),
        )


def test_unsupported_provider_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            llm_provider="unsupported",  # type: ignore[arg-type]
        )
