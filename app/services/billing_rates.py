"""What inviting a guest costs. The administrator sets it; neither the user nor the model ever can.

Billing rules (LGPSM backend, billing.service and channelPricing): nothing is sent free. Email, WhatsApp, both together and a printed
card each have a price per guest, plus GST, paid by the organizer before it goes out. A guest who had one channel and then gets the
other pays the difference up to the price of both; sending again on a channel already received costs nothing. An administrator sending
for them chooses: ask for payment first (Pay Now), send and have it paid by the event's end (Pay Later), or record money already received
(Payment Settled). The prices are the organizer's own when the administrator set them, otherwise the platform's; GST is 18% until
changed. Creating an event costs nothing. A backend that answers with a single rate is one from before per-channel prices.

The figures are read from the backend (tools/custom/billing.py). When one cannot be read, the platform's default is used and the
plan says it is assumed.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.core.config import get_settings

RateSource = Literal["organizer_rate", "platform_rate", "assumed_default"]
GstSource = Literal["backend", "assumed_default"]


CHANNELS = {"email": "email", "whatsapp": "WhatsApp", "all": "email and WhatsApp", "card": "printed card"}


@dataclass(frozen=True)
class BillingRates:
    rate_per_invitee: Decimal
    gst_percent: Decimal
    rate_source: RateSource = "assumed_default"
    gst_source: GstSource = "assumed_default"
    # (channel, price per guest) as the backend gave them; empty when it gave a single rate only
    channels: tuple[tuple[str, Decimal], ...] = ()


def most_per_guest(rates: BillingRates, invitation_type: str) -> Decimal:
    """The most one guest can come to for this kind of invitation."""
    prices = dict(rates.channels)
    if not prices:
        return rates.rate_per_invitee
    digital = prices["all"] if invitation_type != "PRINT" else Decimal(0)
    printed = prices["card"] if invitation_type != "DIGITAL" else Decimal(0)
    return digital + printed


def price_line(prices: dict) -> str:
    return ", ".join(f"{label} ₹{prices[key]}" for key, label in CHANNELS.items())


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
