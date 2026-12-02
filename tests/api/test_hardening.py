"""Phase 12: limits, health, logs and retention."""

import io
import json
import logging
from typing import Any

import pytest
from pymongo.errors import OperationFailure

from app.api import limits
from app.api.routes import health
from app.core.config import get_settings
from app.core.logging import JsonFormatter, clean, path_shape
from app.persistence.indexes import ensure_indexes
from tests.api.harness import COMPLETE, Harness


# ---------------------------------------------------------------- rate limits
def test_one_person_cannot_flood_the_assistant(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "messages_per_minute", 3)
    first = api.send(COMPLETE).json()

    sent = [api.send("please wait", thread=first["thread_id"]) for _ in range(4)]

    assert [r.status_code for r in sent] == [200, 200, 429, 429]
    assert int(sent[2].headers["Retry-After"]) >= 1 and "Too many messages" in sent[2].json()["detail"]


def test_a_limit_is_for_one_person_only(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "messages_per_minute", 1)

    assert api.send(COMPLETE).status_code == 201
    assert api.send(COMPLETE).status_code == 429
    assert api.send(COMPLETE, "admin-token", organizer_id="650000000000000000000001").status_code == 201


def test_new_conversations_are_limited_more_tightly(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "new_conversations_per_hour", 2)

    codes = [api.send("create an event").status_code for _ in range(3)]

    assert codes == [201, 201, 429]


def test_decisions_count_as_messages(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    plans = [api.send(COMPLETE).json()["approval"]["approval_id"] for _ in range(2)]
    monkeypatch.setattr(get_settings(), "messages_per_minute", 1)
    limits.reset()

    codes = [api.client.post(f"/api/agent/approvals/{i}", json={"decision": "reject"}, headers={"Authorization": "Bearer organizer-token"}).status_code for i in plans]

    assert codes == [200, 429]


def test_the_window_moves_on() -> None:
    now = [0.0]
    window = limits.SlidingWindow(lambda: 2, 60, clock=lambda: now[0])

    assert [window.hit("u"), window.hit("u")] == [0, 0]
    assert window.hit("u") == 61
    now[0] = 30
    assert window.hit("u") == 31
    now[0] = 61
    assert window.hit("u") == 0


# ---------------------------------------------------------------- health
def test_liveness_needs_nothing_else(api: Harness) -> None:
    assert api.client.get("/api/health").json()["status"] == "ok"


@pytest.mark.parametrize(("database", "platform", "model", "code"), [
    (True, True, True, 200), (True, True, False, 200), (False, True, True, 503), (True, False, True, 503), (False, False, False, 503),
])
def test_ready_means_the_database_and_the_platform_answer(api: Harness, monkeypatch: pytest.MonkeyPatch, database: bool, platform: bool, model: bool, code: int) -> None:
    monkeypatch.setattr(health, "_database", lambda: database)
    monkeypatch.setattr(health, "_backend", lambda: platform)
    monkeypatch.setattr(health, "_model", lambda: model)

    reply = api.client.get("/api/health/ready")

    assert reply.status_code == code
    assert reply.json()["checks"] == {name: {"ok": ok, "ms": reply.json()["checks"][name]["ms"]} for name, ok in (("database", database), ("platform", platform), ("model", model))}
    assert reply.json()["status"] == ("ready" if code == 200 else "not_ready")


def test_a_check_that_fails_is_not_ready_and_says_nothing_about_why(api: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> bool:
        raise RuntimeError("mongodb://user:secret@host/db refused the connection")

    monkeypatch.setattr(health, "_database", broken)
    monkeypatch.setattr(health, "_backend", lambda: True)
    monkeypatch.setattr(health, "_model", lambda: True)

    reply = api.client.get("/api/health/ready")

    assert reply.status_code == 503 and "secret" not in reply.text


# ---------------------------------------------------------------- logs
@pytest.fixture
def lines():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("app")
    old = (logger.handlers, logger.level, logger.propagate)
    logger.handlers, logger.propagate = [handler], False
    logger.setLevel(logging.INFO)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    logger.handlers, logger.level, logger.propagate = old[0], old[1], old[2]


def test_a_turn_is_logged_with_its_thread_run_nodes_and_calls(api: Harness, lines) -> None:
    body = api.send(COMPLETE).json()

    logged = lines()
    turn = next(line for line in logged if line["event"] == "turn")
    assert turn["thread_id"] == body["thread_id"] and turn["run_id"] and turn["outcome"] == "awaiting_approval" and turn["duration_ms"] >= 0
    nodes = [line for line in logged if line["event"] == "node"]
    assert {"load_thread", "check_policy"} <= {n["node"] for n in nodes} and all(n["thread_id"] == body["thread_id"] and "duration_ms" in n for n in nodes)
    calls = [line for line in logged if line["event"] == "backend_call"]
    assert calls and {"/api/users/profile", "/api/v1/categories"} <= {c["path"] for c in calls}
    assert all(c["outcome"] == "ok" and c["method"] == "GET" for c in calls)


def test_a_failed_call_and_a_creation_are_logged_by_their_outcome(api: Harness, lines) -> None:
    body = api.send(COMPLETE).json()
    api.backend.failures["/api/v1/settings/event-features"] = 503
    option = next(o["value"] for o in body["questions"][0]["options"] if o["label"] == "Approve")

    api.answer(body["thread_id"], approval=option)

    outcomes = {(c["path"], c["outcome"]) for c in lines() if c["event"] == "backend_call"}
    assert ("/api/v1/settings/event-features", "UNAVAILABLE") in outcomes


def test_a_creation_logs_the_path_without_ids(api: Harness, lines) -> None:
    body = api.send(COMPLETE).json()
    option = next(o["value"] for o in body["questions"][0]["options"] if o["label"] == "Approve")
    api.answer(body["thread_id"], approval=option)

    paths = {c["path"] for c in lines() if c["event"] == "backend_call"}

    assert {"/api/v1/events", "/api/v1/events/:id/sessions", "/api/v1/events/:id"} <= paths


def test_no_secret_and_nothing_typed_is_ever_logged(api: Harness, lines) -> None:
    message = COMPLETE + ", my password is Hunter2!x and call me on 9876543210"
    body = api.send(message).json()
    option = next(o["value"] for o in body["questions"][0]["options"] if o["label"] == "Approve")
    api.answer(body["thread_id"], approval=option)

    text = json.dumps(lines())

    for forbidden in ("organizer-token", "Bearer", "Hunter2", "Soil Summit", "Soil Trust", "9876543210", "Pune", approval_part(option)):
        assert forbidden not in text, forbidden


def approval_part(option: str) -> str:
    return option.split(":", 1)[1]


def test_what_a_failure_says_is_not_logged_only_its_kind(api: Harness, lines, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.graph.conversation import nodes

    def fails(*_: Any, **__: Any):
        raise RuntimeError("the user typed Hunter2 here")

    monkeypatch.setattr(nodes, "check_policy_text", fails, raising=False)
    monkeypatch.setattr("app.graph.conversation.nodes.screen", fails)
    with pytest.raises(RuntimeError):
        api.send(COMPLETE)

    logged = lines()
    assert [line["outcome"] for line in logged if line["event"] == "turn"] == ["failed"]
    assert next(line for line in logged if line["event"] == "turn")["error"] == "RuntimeError" and "Hunter2" not in json.dumps(logged)


def test_fields_named_like_secrets_or_text_are_dropped_and_long_ones_cut() -> None:
    kept = clean({"token": "x", "Authorization": "y", "message": "hi", "plan_text": "z", "node": "a" * 500, "duration_ms": 4})

    assert kept == {"node": "a" * 200, "duration_ms": 4}
    assert path_shape("/api/v1/events/650000000000000000000001/sessions?limit=200") == "/api/v1/events/:id/sessions"
    assert path_shape("/api/agent/approvals/a1b2c3d4-2345-6789-4321-abcdefabcdef") == "/api/agent/approvals/:id"


# ---------------------------------------------------------------- retention
class Collection:
    def __init__(self, fails: bool = False) -> None:
        self.indexes: list[tuple[Any, dict]] = []
        self.fails = fails

    def create_index(self, keys: Any, **options: Any) -> None:
        if options.get("expireAfterSeconds") is not None and self.fails:
            raise OperationFailure("index exists with different options")
        self.indexes.append((keys, options))


class Database:
    def __init__(self, fails: bool = False) -> None:
        self.collections: dict[str, Collection] = {}
        self.fails = fails
        self.commands: list[tuple] = []

    def __getitem__(self, name: str) -> Collection:
        return self.collections.setdefault(name, Collection(self.fails and name == "agent_messages"))

    def command(self, *args: Any, **kwargs: Any) -> None:
        self.commands.append((args, kwargs))


def test_only_messages_expire() -> None:
    database = Database()

    ensure_indexes(database, retention_days=30)  # type: ignore[arg-type]

    expiring = {name: [o for _, o in c.indexes if "expireAfterSeconds" in o] for name, c in database.collections.items()}
    assert {name: found for name, found in expiring.items() if found} == {"agent_messages": [{"expireAfterSeconds": 30 * 86400, "name": "messages_expire"}]}


def test_a_changed_period_updates_the_existing_index() -> None:
    database = Database(fails=True)

    ensure_indexes(database, retention_days=7)  # type: ignore[arg-type]

    assert database.commands == [(("collMod", "agent_messages"), {"index": {"name": "messages_expire", "expireAfterSeconds": 7 * 86400}})]


def test_the_period_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "message_retention_days", 14)
    database = Database()

    ensure_indexes(database)  # type: ignore[arg-type]

    assert any(o.get("expireAfterSeconds") == 14 * 86400 for _, o in database.collections["agent_messages"].indexes)
