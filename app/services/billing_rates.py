"""What an invitation costs. The administrator sets it; neither the user nor the model ever can.

Billing rules (LGPSM backend, billing.service): each guest whose invitation is sent, or whose printed card is downloaded, is billed
once at the organizer's rate plus GST, paid before it goes out. The rate is the organizer's own when the administrator set one,
otherwise the platform rate (₹3 until changed); GST is 18% until changed. Creating an event costs nothing.

Until the agent is connected to the backend (Phase 6) it only knows the platform defaults, and says so.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.core.config import get_settings


@dataclass(frozen=True)
class BillingRates:
    rate_per_invitee: Decimal
    gst_percent: Decimal
    source: Literal["platform_default", "admin_set"]


def get_billing_rates(user_id: str | None = None) -> BillingRates:
    """The rates for one organizer. Phase 6 replaces this with the backend's figures for `user_id`."""
    settings = get_settings()
    return BillingRates(settings.default_rate_per_invitee, settings.default_gst_percent, "platform_default")


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_for(invitees: int, rates: BillingRates) -> tuple[Decimal, Decimal, Decimal]:
    """(subtotal, GST, total), rounded the way the backend's bill is."""
    subtotal = _money(invitees * rates.rate_per_invitee)
    gst = _money(subtotal * rates.gst_percent / 100)
    return subtotal, gst, _money(subtotal + gst)
