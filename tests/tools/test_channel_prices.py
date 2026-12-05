"""Per-channel prices: read as the backend gives them, and a partial answer is not used."""

from decimal import Decimal

from app.services.billing_rates import BillingRates, most_per_guest, price_for
from app.tools.custom.billing import _channels

PRICES = {"email": 3, "whatsapp": 4, "all": 5, "card": 3}


def test_all_four_prices_or_none() -> None:
    assert dict(_channels(PRICES)) == {key: Decimal(value) for key, value in PRICES.items()}
    assert _channels({"email": 3}) == () and _channels(None) == ()


def test_the_estimate_uses_the_most_a_guest_can_come_to() -> None:
    rates = BillingRates(Decimal(4), Decimal(18), channels=_channels(PRICES))
    assert [most_per_guest(rates, kind) for kind in ("DIGITAL", "PRINT", "BOTH")] == [Decimal(5), Decimal(3), Decimal(8)]
    assert price_for(100, BillingRates(Decimal(5), Decimal(18)))[2] == Decimal("590.00")


def test_a_backend_with_one_rate_keeps_it() -> None:
    assert most_per_guest(BillingRates(Decimal("2.5"), Decimal(18)), "DIGITAL") == Decimal("2.5")
