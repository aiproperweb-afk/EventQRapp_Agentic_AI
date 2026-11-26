"""The administrator's event switches."""

from pydantic import ValidationError

from app.schemas.tools import EventFeatures
from app.tools.custom.backend import BackendClient, BackendError


def get_event_features(client: BackendClient) -> EventFeatures:
    data = client.get("/api/v1/settings/event-features")
    try:
        if not isinstance(data, dict) or "allowEventRSVP" not in data or "askFoodPreference" not in data:
            raise ValueError("missing switches")
        return EventFeatures.model_validate({**data, "known": True})
    except (ValueError, ValidationError):
        raise BackendError("BAD_RESPONSE", "The event settings could not be read.") from None
