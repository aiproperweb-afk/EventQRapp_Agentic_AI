"""What the agent knows about the platform during one request, and as whom it asks.

The graph reads it through `current_platform()`. It is held in a context variable for the length of a run, never in graph state, so
the user's token cannot end up in a checkpoint. Without a sign-in (notebooks, unit tests) the offline platform answers: no category
list, the default price, and everything marked as assumed.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeVar

from app.schemas.tools import Category, CurrentUser, EventFeatures, Organizer
from app.services.billing_rates import BillingRates, default_rates
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.billing import get_price
from app.tools.custom.cards import search_cards
from app.tools.custom.categories import search_categories
from app.tools.custom.features import get_event_features
from app.tools.custom.user import find_organizers, get_organizer

T = TypeVar("T")
log = logging.getLogger(__name__)


class Platform:
    """The offline platform; the signed-in one overrides what it can really answer."""

    user: CurrentUser | None = None
    requested_organizer_id: str | None = None

    def categories(self) -> list[Category] | None:
        """None when the list is not available."""
        return None

    def cards(self) -> list[dict] | None:
        """The card designs. None when they cannot be read."""
        return None

    def features(self) -> EventFeatures:
        return EventFeatures(known=False)

    def price(self, organizer_id: str | None) -> BillingRates:
        return default_rates()

    def organizer(self, organizer_id: str) -> Organizer | None:
        return None

    def find_organizers(self, name: str) -> list[Organizer] | None:
        """None when organizers cannot be searched."""
        return None


class BackendPlatform(Platform):
    """The LGPSM backend, asked as the signed-in user. Each answer is read once per request."""

    def __init__(self, client: BackendClient, user: CurrentUser, requested_organizer_id: str | None = None) -> None:
        self.client = client
        self.user = user
        self.requested_organizer_id = requested_organizer_id
        self._read: dict[str, object] = {}

    def _once(self, key: str, read: Callable[[], T], otherwise: T) -> T:
        if key not in self._read:
            try:
                self._read[key] = read()
            except BackendError as exc:
                # a sign-in that stopped working ends the request; anything else leaves the answer unknown
                if exc.code in ("UNAUTHORIZED", "ACCOUNT_INACTIVE"):
                    raise
                log.warning("Backend read %s failed: %s", key, exc.code)
                self._read[key] = otherwise
        return self._read[key]  # type: ignore[return-value]

    def categories(self) -> list[Category] | None:
        return self._once("categories", lambda: search_categories(self.client), None)

    def cards(self) -> list[dict] | None:
        return self._once("cards", lambda: search_cards(self.client), None)

    def features(self) -> EventFeatures:
        return self._once("features", lambda: get_event_features(self.client), EventFeatures(known=False))

    def price(self, organizer_id: str | None) -> BillingRates:
        return self._once(f"price:{organizer_id}", lambda: get_price(self.client, self.user, organizer_id), default_rates())

    def organizer(self, organizer_id: str) -> Organizer | None:
        return self._once(f"organizer:{organizer_id}", lambda: get_organizer(self.client, organizer_id), None)

    def find_organizers(self, name: str) -> list[Organizer] | None:
        return self._once(f"organizers:{name}", lambda: find_organizers(self.client, name), None)


_OFFLINE = Platform()
_current: ContextVar[Platform] = ContextVar("lgpsm_platform", default=_OFFLINE)


def current_platform() -> Platform:
    return _current.get()


@contextmanager
def use_platform(platform: Platform | None) -> Iterator[Platform]:
    token = _current.set(platform or _OFFLINE)
    try:
        yield _current.get()
    finally:
        _current.reset(token)
