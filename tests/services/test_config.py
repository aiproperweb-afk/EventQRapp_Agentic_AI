import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_default_settings() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_name == "LGPSM Agent Service"
    assert settings.app_version == "0.1.0"
    assert str(settings.lgpsm_backend_base_url) == (
        "https://lgpsm-backend-vzuz.onrender.com/"
    )
    assert settings.backend_timeout_seconds == 10.0
    assert settings.llm_provider == "ollama"
    assert settings.llm_model == "gemma2:2b"
    assert str(settings.llm_base_url) == "http://localhost:11434/"
    assert settings.llm_temperature == 0.0
    assert settings.production_llm_api_key is None


def test_environment_variables_override_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "AGENT_APP_NAME",
        "LGPSM Test Agent",
    )
    monkeypatch.setenv(
        "AGENT_LGPSM_BACKEND_BASE_URL",
        "https://lgpsm-backend-vzuz.onrender.com/",
    )
    monkeypatch.setenv(
        "AGENT_BACKEND_TIMEOUT_SECONDS",
        "15",
    )

    settings = Settings(_env_file=None)

    assert settings.app_name == "LGPSM Test Agent"
    assert str(settings.lgpsm_backend_base_url) == "https://lgpsm-backend-vzuz.onrender.com/"
    assert settings.backend_timeout_seconds == 15.0


@pytest.mark.parametrize("timeout", ["0", "-1", "61"])
def test_invalid_timeout_is_rejected(timeout: str) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            backend_timeout_seconds=float(timeout),
        )
