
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


def test_the_google_provider_needs_a_key_and_a_model_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.llm import _google

    with pytest.raises(ValueError, match="AGENT_PRODUCTION_LLM_API_KEY"):
        _google(Settings(_env_file=None, llm_provider="google"))
    with pytest.raises(ValueError, match="AGENT_LLM_MODEL"):
        _google(Settings(_env_file=None, llm_provider="google", production_llm_api_key="not-a-real-key"))


def test_the_google_model_is_built_with_the_key_and_never_shows_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.llm import _google

    settings = Settings(_env_file=None, llm_provider="google", llm_model="a-google-model", production_llm_api_key="not-a-real-key", llm_timeout_seconds=30)

    model = _google(settings)

    assert type(model).__name__ == "ChatGoogleGenerativeAI" and model.model.endswith("a-google-model")
    assert "not-a-real-key" not in repr(settings) and "not-a-real-key" not in repr(model)


def test_readiness_reports_the_google_model_without_calling_out(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routes import health
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "google")
    monkeypatch.setattr(settings, "llm_model", "a-google-model")
    monkeypatch.setattr(settings, "production_llm_api_key", "not-a-real-key")
    monkeypatch.setattr(health.httpx, "get", lambda *a, **k: pytest.fail("a request was made"))

    assert health._model() is True
    monkeypatch.setattr(settings, "production_llm_api_key", None)
    assert health._model() is False
