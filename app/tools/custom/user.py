"""Who is signed in, and (for administrators) which organizer an event is for."""

from typing import Any

from pydantic import ValidationError

from app.schemas.tools import CurrentUser, Organizer
from app.tools.custom.backend import BackendClient, BackendError

OBJECT_ID_LENGTH = 24


def _is_object_id(value: str) -> bool:
    return len(value) == OBJECT_ID_LENGTH and all(c in "0123456789abcdefABCDEF" for c in value)


def get_current_user(client: BackendClient) -> CurrentUser:
    """The owner of the client's token, as the backend knows them."""
    raw = client.get("/api/users/profile")
    if isinstance(raw, dict):
        profile = raw.get("profile") or {}
        name = profile.get("organizationName") if profile.get("organizationType") != "INDIVIDUAL" else None
        raw = {**raw, "phone": raw.get("phone") or "", "organization_name": name or ""}
    try:
        return CurrentUser.model_validate(raw)
    except ValidationError:
        raise BackendError("BAD_RESPONSE", "The signed-in account could not be read.") from None


def _organizer(raw: Any) -> Organizer | None:
    if not isinstance(raw, dict) or raw.get("role") != "ORGANIZER" or raw.get("isActive") is False:
        return None
    profile = raw.get("profile") or {}
    name = profile.get("organizationName") if profile.get("organizationType") != "INDIVIDUAL" else None
    try:
        return Organizer.model_validate({**raw, "organization_name": name or ""})
    except ValidationError:
        return None


def get_organizer(client: BackendClient, organizer_id: str) -> Organizer | None:
    """An active organizer by id (administrators only); None when there is no such organizer."""
    if not _is_object_id(organizer_id):
        return None
    try:
        return _organizer(client.get(f"/api/users/{organizer_id}"))
    except BackendError as exc:
        if exc.code == "NOT_FOUND":
            return None
        raise


def find_organizers(client: BackendClient, name: str) -> list[Organizer]:
    """Active organizers whose name or e-mail contains `name` (administrators only)."""
    data = client.get("/api/users", {"role": "ORGANIZER", "search": name[:100], "limit": 10})
    found = [_organizer(item) for item in data] if isinstance(data, list) else []
    return [organizer for organizer in found if organizer]
