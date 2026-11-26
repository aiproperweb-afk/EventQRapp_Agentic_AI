import pytest

from app.api.deps import backend_transport, get_agent_service
from app.main import app
from tests.api.harness import Harness


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.tools.custom.backend.call_with_retries", lambda action, **_: action())
    harness = Harness()
    app.dependency_overrides[get_agent_service] = lambda: harness.service
    app.dependency_overrides[backend_transport] = lambda: harness.backend.transport
    yield harness
    app.dependency_overrides.clear()
