"""What inviting a guest costs. The administrator sets it; neither the user nor the model ever can.

Billing rules (LGPSM backend, billing.service): email invitations are free. Each guest invited on WhatsApp, or whose printed card is
downloaded, is billed once at the organizer's rate plus GST, paid by the organizer before it goes out. An administrator sending for
them chooses: ask for payment first (Pay Now), send and have it paid by the event's end (Pay Later), or record money already received
(Payment Settled). The rate is the organizer's own when the administrator set one, otherwise the platform rate (₹3 until changed); GST
is 18% until changed. Creating an event costs nothing.

The figures are read from the backend (tools/custom/billing.py). When one cannot be read, the platform's default is used and the
plan says it is assumed.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.core.config import get_settings

RateSource = Literal["organizer_rate", "platform_rate", "assumed_default"]
GstSource = Literal["backend", "assumed_default"]


@dataclass(frozen=True)
class BillingRates:
    rate_per_invitee: Decimal
    gst_percent: Decimal
    rate_source: RateSource = "assumed_default"
    gst_source: GstSource = "assumed_default"


def default_rates() -> BillingRates:
    """The platform's default price, used only for what the backend did not tell us."""
    settings = get_settings()
    return BillingRates(settings.default_rate_per_invitee, settings.default_gst_percent)


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def price_for(invitees: int, rates: BillingRates) -> tuple[Decimal, Decimal, Decimal]:
    """(subtotal, GST, total), rounded the way the backend's bill is."""
    subtotal = _money(invitees * rates.rate_per_invitee)
    gst = _money(subtotal * rates.gst_percent / 100)
    return subtotal, gst, _money(subtotal + gst)
