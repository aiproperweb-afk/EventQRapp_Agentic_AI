"""Shared test setup: no test ever talks to a real model.

By default the graphs get a model that is "offline", so they take their rule-based path. A test that needs particular model output
patches `get_chat_model` itself, which overrides this.
"""

from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def offline_model(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    model = MagicMock(name="offline-model")
    model.invoke.side_effect = ConnectionError("no model in tests")
    model.with_structured_output.return_value.invoke.side_effect = ConnectionError("no model in tests")
    monkeypatch.setattr("app.graph.conversation.nodes.get_chat_model", lambda: model)
    return model


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with nobody having used the assistant, and with limits no ordinary test reaches."""
    from app.api import limits
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "messages_per_minute", 10_000)
    monkeypatch.setattr(get_settings(), "new_conversations_per_hour", 10_000)
    limits.reset()


@pytest.fixture(autouse=True)
def no_real_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may reach a real LGPSM server: a client made without a fake transport talks to an address that does not exist."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "lgpsm_backend_base_url", "http://backend.invalid")
