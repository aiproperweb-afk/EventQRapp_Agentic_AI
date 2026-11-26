"""A stand-in for the LGPSM backend, answering with the shapes its routes use. Real replies are checked by tests/contract."""

from typing import Any

import httpx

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
        self.phones: dict[str, str] = {}
        self.features = {"allowEventRSVP": True, "askFoodPreference": True}
        self.platform_rate, self.gst = 3, 18
        self.custom_rates: dict[str, float] = {}
        self.organizer_rate_endpoint = True
        # path -> a status code (or an exception) to answer with instead
        self.failures: dict[str, Any] = {}

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        assert request.method == "GET", "the agent only reads"
        failure = self.failures.get(path)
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
        data = self.data(path, dict(request.url.params), me)
        if data is None:
            return httpx.Response(404, json={"success": False, "message": "Route not found"})
        if data == "forbidden":
            return httpx.Response(403, json={"success": False, "message": "Forbidden. Insufficient permissions."})
        return httpx.Response(200, json={"success": True, "data": data})

    def data(self, path: str, params: dict[str, str], me: dict[str, Any]) -> Any:
        admin = me["role"] == "ADMIN"
        organizers = [u for u in USERS.values() if u["role"] == "ORGANIZER"]
        if path == "/api/users/profile":
            return me
        if path == "/api/v1/categories":
            return self.categories
        if path == "/api/v1/settings/event-features":
            return self.features
        if path == "/api/v1/settings/pricing":
            return {"ratePerInvitee": self.platform_rate, "gstPercent": self.gst, "currency": "INR"} if admin else "forbidden"
        if path == "/api/v1/billing/rate":
            if not self.organizer_rate_endpoint:
                return None
            custom = self.custom_rates.get(me["_id"])
            return {"ratePerInvitee": custom if custom is not None else self.platform_rate, "gstPercent": self.gst, "custom": custom is not None}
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
