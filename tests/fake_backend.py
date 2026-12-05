"""A stand-in for the LGPSM backend, answering with the shapes its routes use. Real replies are checked by tests/contract."""

import json
import re
from collections.abc import Callable
from typing import Any

import httpx

EVENTS = "/api/v1/events"
EVENT = re.compile(rf"{EVENTS}/([0-9a-f]{{24}})")
EVENT_SESSIONS = re.compile(rf"{EVENTS}/([0-9a-f]{{24}})/sessions")

ORGANIZER_ID = "650000000000000000000001"
OTHER_ID = "650000000000000000000002"
ADMIN_ID = "650000000000000000000009"
STAFF_ID = "650000000000000000000005"

CORPORATE, SOCIAL, CHARITY = "660000000000000000000001", "660000000000000000000002", "660000000000000000000003"
CATEGORIES = [
    {"_id": CORPORATE, "name": "Corporate", "isActive": True, "subcategories": [
        {"_id": "661000000000000000000001", "name": "Conference", "isActive": True},
        {"_id": "661000000000000000000002", "name": "Awards & Recognition", "isActive": True},
        {"_id": "661000000000000000000003", "name": "Retired kind", "isActive": False},
    ]},
    {"_id": SOCIAL, "name": "Social", "isActive": True, "subcategories": [
        {"_id": "661000000000000000000004", "name": "Wedding", "isActive": True},
        {"_id": "661000000000000000000005", "name": "Meetup", "isActive": True},
    ]},
    {"_id": CHARITY, "name": "Charity", "isActive": True, "subcategories": []},
]


def user(user_id: str, role: str, name: str, **extra: Any) -> dict[str, Any]:
    return {"_id": user_id, "fullName": name, "email": f"{name.split()[0].lower()}@example.test", "role": role, "isActive": True, **extra}


USERS = {
    "organizer-token": user(ORGANIZER_ID, "ORGANIZER", "Asha Organizer", profile={"organizationType": "ORGANIZATION", "organizationName": "Soil Trust"}),
    "other-token": user(OTHER_ID, "ORGANIZER", "Bimal Other", profile={"organizationType": "INDIVIDUAL"}),
    "admin-token": user(ADMIN_ID, "ADMIN", "Chitra Admin"),
    "staff-token": user(STAFF_ID, "SYSTEM_USER", "Dev Staff"),
}


class FakeBackend:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.categories: list[dict[str, Any]] = CATEGORIES
        self.cards: list[dict[str, Any]] = []
        self.phones: dict[str, str] = {}
        self.features = {"allowEventRSVP": True, "askFoodPreference": True}
        self.platform_rate, self.gst = 3, 18
        self.channel_rates: dict[str, float] | None = None
        self.custom_rates: dict[str, float] = {}
        self.organizer_rate_endpoint = True
        # path -> a status code (or an exception) to answer a read with instead
        self.failures: dict[str, Any] = {}
        # off (or a rule saying when), so that a write nobody approved fails loudly
        self.accepts_writes: bool | Callable[[], bool] = False
        self.events: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, list[dict[str, Any]]] = {}
        # (user, Idempotency-Key) -> the body first sent and the answer given (None while it is still running)
        self.keys: dict[tuple[str, str], dict[str, Any]] = {}
        # every write received: path, body, Idempotency-Key
        self.sent: list[tuple[str, dict[str, Any], str | None]] = []
        self.write_failures: list[tuple[Any, bool]] = []
        # tasks on existing events: what was changed (method, path, body), the headers sent, and what there is to change
        self.changed: list[tuple[str, str, dict[str, Any] | None]] = []
        self.headers: list[dict[str, str]] = []
        self.change_failures: list[httpx.Response] = []
        self.guests: dict[str, list[dict[str, Any]]] = {}
        self.assignments: dict[str, list[dict[str, Any]]] = {}

    def fail_write(self, failure: Any, *, carried_out: bool = False) -> None:
        """Answer the next write with `failure` (an exception, a status code or a reply), after doing it when `carried_out`."""
        self.write_failures.append((failure, carried_out))

    def fail_change(self, status: int, code: str, message: str) -> None:
        self.change_failures.append(httpx.Response(status, json={"success": False, "code": code, "message": message}))

    def change(self, request: httpx.Request) -> httpx.Response:
        assert self.accepts_writes is True, "a change was sent that the test did not expect"
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        if self.change_failures:
            return self.change_failures.pop(0)
        self.changed.append((request.method, path, body))
        self.headers.append(dict(request.headers))
        if found := re.fullmatch(rf"{EVENTS}/([0-9a-f]{{24}})/assignments", path):
            number = sum(len(rows) for rows in self.assignments.values()) + 1
            person = next(u for u in USERS.values() if u["_id"] == body["userId"])
            self.assignments.setdefault(found[1], []).append({"_id": f"6a{number:022x}", "userId": person})
        return httpx.Response(200, json={"success": True})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        writing = request.method != "GET"
        # creating an event and its sessions is `post`; everything else that writes is a confirmed task
        creating = request.method == "POST" and (path == EVENTS or EVENT_SESSIONS.fullmatch(path))
        if writing and not creating:
            return self.change(request)
        if writing:
            allowed = request.method == "POST" and (path == EVENTS or EVENT_SESSIONS.fullmatch(path))
            open_ = self.accepts_writes() if callable(self.accepts_writes) else self.accepts_writes
            assert open_ and allowed, "the agent only reads, except to create an approved event and its sessions"
        failure = None if writing else self.failures.get(path)
        if isinstance(failure, Exception):
            raise failure
        if failure:
            return httpx.Response(failure, json={"success": False, "message": f"failed with {failure}"})
        me = USERS.get(request.headers.get("Authorization", "").removeprefix("Bearer "))
        if me is None:
            return httpx.Response(401, json={"success": False, "message": "Invalid or expired token."})
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token in self.phones:
            me = {**me, "phone": self.phones[token]}
        if writing:
            return self.write(path, json.loads(request.content), request.headers.get("Idempotency-Key"), me)
        data = self.data(path, dict(request.url.params), me)
        if data is None:
            return httpx.Response(404, json={"success": False, "message": "Route not found"})
        if data == "forbidden":
            return httpx.Response(403, json={"success": False, "message": "Forbidden. Insufficient permissions."})
        return httpx.Response(200, json={"success": True, "data": data})

    def write(self, path: str, body: dict[str, Any], key: str | None, me: dict[str, Any]) -> httpx.Response:
        self.sent.append((path, body, key))
        failure, carried_out = self.write_failures.pop(0) if self.write_failures else (None, True)
        held = (me["_id"], key)
        new_key = held not in self.keys
        reply = self.create(path, body, key if path == EVENTS else None, me) if carried_out else None
        if failure is None:
            return reply
        if isinstance(failure, Exception):
            raise failure
        if isinstance(failure, httpx.Response):
            return failure
        # the backend forgets the key of a request that ran and did not succeed; one refused at the door leaves an earlier result
        if new_key:
            self.keys.pop(held, None)
        return httpx.Response(failure, json={"success": False, "message": f"failed with {failure}"})

    def create(self, path: str, body: dict[str, Any], key: str | None, me: dict[str, Any]) -> httpx.Response:
        if path != EVENTS:
            event_id = EVENT_SESSIONS.fullmatch(path)[1]
            if not self.visible(event_id, me):
                return httpx.Response(404, json={"error": "Not Found", "message": "Event not found or inaccessible"})
            made = self.add_session(event_id, body["name"], body["schedule"]["start"], body["schedule"]["end"])
            return httpx.Response(201, json={"success": True, "data": made})
        if key and (earlier := self.keys.get((me["_id"], key))):
            if earlier["body"] != body:
                return httpx.Response(422, json={"success": False, "code": "IDEMPOTENCY_KEY_REUSED", "message": "Key used for a different request."})
            if earlier["reply"] is None:
                return httpx.Response(409, json={"success": False, "code": "REQUEST_IN_PROGRESS", "message": "This request is already being processed."})
            return httpx.Response(201, json=earlier["reply"], headers={"Idempotent-Replay": "true"})
        event_id = f"67{len(self.events) + 1:022x}"
        owner = body.get("organizerId") if me["role"] == "ADMIN" else me["_id"]
        kept = {k: v for k, v in body.items() if k not in ("organizerIds", "organizerId")}
        self.events[event_id] = {
            **kept, "_id": event_id, "status": "PUBLISHED", "organizerId": {"_id": owner, "email": "private@example.test"},
            "categoryId": {"_id": body["categoryId"], "name": "filled in"},
        }
        reply = {"success": True, "data": {"eventId": event_id, "status": "published", "createdAt": "2030-06-01T00:00:00.000Z"}}
        if key:
            self.keys[(me["_id"], key)] = {"body": body, "reply": reply}
        return httpx.Response(201, json=reply)

    def add_session(self, event_id: str, name: str, start: str, end: str) -> dict[str, Any]:
        number = sum(len(s) for s in self.sessions.values()) + 1
        made = {"_id": f"68{number:022x}", "eventId": event_id, "name": name, "schedule": {"start": start, "end": end}}
        self.sessions.setdefault(event_id, []).append(made)
        return made

    def visible(self, event_id: str, me: dict[str, Any]) -> bool:
        event = self.events.get(event_id)
        return bool(event) and (me["role"] == "ADMIN" or event["organizerId"]["_id"] == me["_id"])

    def data(self, path: str, params: dict[str, str], me: dict[str, Any]) -> Any:
        if path == EVENTS:
            return [e for event_id, e in self.events.items() if self.visible(event_id, me)]
        if found := re.fullmatch(rf"{EVENTS}/([0-9a-f]{{24}})/(invitees|assignments)", path):
            if not self.visible(found[1], me):
                return None
            if found[2] == "assignments":
                return self.assignments.get(found[1], [])
            wanted = params.get("search", "").casefold()
            return [g for g in self.guests.get(found[1], []) if any(wanted in str(g.get(k, "")).casefold() for k in ("name", "email", "mobile"))]
        if path == "/api/users" and params.get("role") == "SYSTEM_USER":
            return [u for u in USERS.values() if u["role"] == "SYSTEM_USER"]
        if found := EVENT_SESSIONS.fullmatch(path):
            if not self.visible(found[1], me):
                return None
            return sorted(self.sessions.get(found[1], []), key=lambda s: s["schedule"]["start"])[: int(params.get("limit", 10))]
        if found := EVENT.fullmatch(path):
            return self.events[found[1]] if self.visible(found[1], me) else None
        admin = me["role"] == "ADMIN"
        organizers = [u for u in USERS.values() if u["role"] == "ORGANIZER"]
        if path == "/api/users/profile":
            return me
        if path == "/api/v1/categories":
            return self.categories
        if path == "/api/v1/templates":
            return self.cards
        if path == "/api/v1/settings/event-features":
            return self.features
        if path == "/api/v1/settings/pricing":
            return {"ratePerInvitee": self.platform_rate, "gstPercent": self.gst, "currency": "INR"} if admin else "forbidden"
        if path == "/api/v1/billing/rate":
            if not self.organizer_rate_endpoint:
                return None
            custom = self.custom_rates.get(me["_id"])
            return {"ratePerInvitee": custom if custom is not None else self.platform_rate, "gstPercent": self.gst, "custom": custom is not None, "rates": self.channel_rates}
        if path == "/api/users":
            wanted = params.get("search", "").casefold()
            return [u for u in organizers if wanted in u["fullName"].casefold() or wanted in u["email"]] if admin else "forbidden"
        if path.startswith("/api/users/") and not admin:
            return "forbidden"
        if path.endswith("/rate"):
            custom = self.custom_rates.get(path.split("/")[-2])
            return {"customRate": custom, "defaultRate": self.platform_rate, "effectiveRate": custom if custom is not None else self.platform_rate, "currency": "INR"}
        if path.startswith("/api/users/"):
            return next((u for u in USERS.values() if u["_id"] == path.rsplit("/", 1)[1]), None)
        return None
