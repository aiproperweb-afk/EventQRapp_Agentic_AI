"""The price per invitation and GST, as the administrator set them. Read only: nothing here can change a price.

Administrators can read any organizer's rate. An organizer reads their own with `GET /api/v1/billing/rate`, which answers with the
rate and GST only. A backend without it gives the labelled default. Bills, payments and invoices are never read.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from app.schemas.tools import CurrentUser
from app.services.billing_rates import BillingRates, default_rates
from app.tools.custom.backend import BackendClient, BackendError


def _amount(value: Any, highest: int) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 <= amount <= highest else None


def _read(client: BackendClient, path: str) -> dict[str, Any]:
    """The reply as a dictionary; empty when this price source cannot be used (the caller then falls back, and says so)."""
    try:
        data = client.get(path)
    except BackendError as exc:
        if exc.code == "UNAUTHORIZED":
            raise
        return {}
    return data if isinstance(data, dict) else {}


def get_price(client: BackendClient, user: CurrentUser, organizer_id: str | None) -> BillingRates:
    """The price that applies to `organizer_id`'s invitations, saying where each figure came from."""
    fallback = default_rates()
    rate: Decimal | None = None
    rate_source = fallback.rate_source
    gst: Decimal | None = None

    if user.role == "ADMIN":
        if organizer_id:
            own = _read(client, f"/api/users/{organizer_id}/rate")
            rate = _amount(own.get("effectiveRate"), 10_000)
            if rate is not None:
                rate_source = "organizer_rate" if own.get("customRate") is not None else "platform_rate"
        gst = _amount(_read(client, "/api/v1/settings/pricing").get("gstPercent"), 50)
    else:
        mine = _read(client, "/api/v1/billing/rate")
        rate = _amount(mine.get("ratePerInvitee"), 10_000)
        if rate is not None:
            rate_source = "organizer_rate" if mine.get("custom") is True else "platform_rate"
        gst = _amount(mine.get("gstPercent"), 50)

    return BillingRates(
        rate_per_invitee=fallback.rate_per_invitee if rate is None else rate,
        gst_percent=fallback.gst_percent if gst is None else gst,
        rate_source=rate_source,
        gst_source=fallback.gst_source if gst is None else "backend",
    )
