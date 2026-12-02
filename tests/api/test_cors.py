"""A browser may call the service only from the addresses it lists."""

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app


def preflight(origin: str):
    return TestClient(app).options(
        "/api/agent/threads", headers={"Origin": origin, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    )


def test_a_listed_web_address_may_call(monkeypatch) -> None:
    reply = preflight("http://localhost:3000")

    assert reply.status_code == 200 and reply.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "authorization" in reply.headers["access-control-allow-headers"].lower()


def test_another_address_may_not() -> None:
    reply = preflight("https://evil.example")

    assert "access-control-allow-origin" not in reply.headers and reply.status_code == 400


def test_nothing_but_reading_and_posting_is_offered() -> None:
    methods = preflight("http://localhost:3000").headers["access-control-allow-methods"]

    assert "DELETE" not in methods and "PUT" not in methods
    assert get_settings().cors_origins
