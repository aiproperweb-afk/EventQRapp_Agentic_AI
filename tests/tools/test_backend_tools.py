"""Contract tests of the backend read tools: replies, refusals, failures, retries and the token's secrecy."""

import logging
from decimal import Decimal

import httpx
import pytest

from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.billing import get_price
from app.tools.custom.categories import search_categories
from app.tools.custom.features import get_event_features
from app.tools.custom.user import find_organizers, get_current_user, get_organizer
from tests.fake_backend import ADMIN_ID, ORGANIZER_ID, OTHER_ID, STAFF_ID, FakeBackend

PROFILE = "/api/users/profile"


def client_for(backend: FakeBackend, token: str = "organizer-token") -> BackendClient:
    return BackendClient(token, base_url="http://backend.test", transport=backend.transport, sleep=lambda _: None)


def test_the_signed_in_user_is_read_with_their_token() -> None:
    user = get_current_user(client_for(FakeBackend()))

    assert (user.user_id, user.role, user.full_name) == (ORGANIZER_ID, "ORGANIZER", "Asha Organizer")


@pytest.mark.parametrize(("status", "code"), [(401, "UNAUTHORIZED"), (403, "FORBIDDEN"), (404, "NOT_FOUND"), (429, "RATE_LIMITED"), (400, "REFUSED"), (302, "REFUSED")])
def test_refusals_are_not_retried(status: int, code: str) -> None:
    backend = FakeBackend()
    backend.failures[PROFILE] = status

    with pytest.raises(BackendError) as error:
        get_current_user(client_for(backend))

    assert (error.value.code, error.value.retryable, len(backend.calls)) == (code, False, 1)


@pytest.mark.parametrize(("failure", "code"), [(503, "UNAVAILABLE"), (500, "UNAVAILABLE"), (httpx.ReadTimeout("slow"), "TIMEOUT"), (httpx.ConnectError("no"), "UNAVAILABLE")])
def test_transient_failures_are_tried_three_times(failure: object, code: str) -> None:
    backend = FakeBackend()
    backend.failures[PROFILE] = failure

    with pytest.raises(BackendError) as error:
        get_current_user(client_for(backend))

    assert (error.value.code, len(backend.calls)) == (code, 3)


def test_a_retry_can_succeed() -> None:
    replies = iter([httpx.Response(503), httpx.Response(200, json={"success": True, "data": [1]})])
    waits: list[float] = []
    client = BackendClient("t", base_url="http://backend.test", transport=httpx.MockTransport(lambda _: next(replies)), sleep=waits.append)

    assert client.get(PROFILE) == [1]
    assert waits == [0.5]


@pytest.mark.parametrize("reply", [
    httpx.Response(200, text="<html>"), httpx.Response(200, json={"success": False}), httpx.Response(200, json={"success": True}), httpx.Response(200, json=[1]),
])
def test_unreadable_replies_are_refused(reply: httpx.Response) -> None:
    client = BackendClient("t", base_url="http://backend.test", transport=httpx.MockTransport(lambda _: reply))

    with pytest.raises(BackendError, match="not understood") as error:
        client.get(PROFILE)

    assert error.value.code == "BAD_RESPONSE"


def test_an_account_without_a_usable_profile_is_refused() -> None:
    client = BackendClient("t", base_url="http://backend.test", transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"success": True, "data": {"role": "ROOT"}})))

    with pytest.raises(BackendError, match="could not be read"):
        get_current_user(client)


def test_the_token_is_never_shown_or_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    backend = FakeBackend()
    secret = "very-secret-token-value"
    client = client_for(backend, secret)

    with pytest.raises(BackendError) as error:
        get_current_user(client)

    assert secret not in f"{client!r} {error.value} {error.value.__dict__} {caplog.text}"


def test_only_active_categories_and_subcategories_are_offered() -> None:
    categories = {c.name: c for c in search_categories(client_for(FakeBackend()))}

    assert set(categories) == {"Corporate", "Social", "Charity"}
    assert [s.name for s in categories["Corporate"].subcategories] == ["Conference", "Awards & Recognition"]


def test_event_switches() -> None:
    backend = FakeBackend()
    backend.features = {"allowEventRSVP": False, "askFoodPreference": True}

    features = get_event_features(client_for(backend))
    assert (features.rsvp, features.food_preference, features.known) == (False, True, True)

    backend.features = {"something": "else"}
    with pytest.raises(BackendError):
        get_event_features(client_for(backend))


def price(backend: FakeBackend, token: str, organizer_id: str | None = ORGANIZER_ID):
    client = client_for(backend, token)
    found = get_price(client, get_current_user(client), organizer_id)
    return found.rate_per_invitee, found.gst_percent, found.rate_source, found.gst_source


def test_an_administrator_reads_the_organizers_own_rate() -> None:
    backend = FakeBackend()
    backend.custom_rates[ORGANIZER_ID] = 2.5
    backend.gst = 12

    assert price(backend, "admin-token") == (Decimal("2.5"), Decimal(12), "organizer_rate", "backend")
    assert price(backend, "admin-token", OTHER_ID) == (Decimal(3), Decimal(12), "platform_rate", "backend")


def test_an_organizer_reads_their_own_rate_and_nothing_else_about_payments() -> None:
    backend = FakeBackend()
    backend.custom_rates[ORGANIZER_ID] = 2.5

    assert price(backend, "organizer-token") == (Decimal("2.5"), Decimal(18), "organizer_rate", "backend")
    assert [c for c in backend.calls if "billing" in c] == ["GET /api/v1/billing/rate"]


def test_a_backend_without_the_rate_endpoint_gives_the_labelled_default() -> None:
    backend = FakeBackend()
    backend.organizer_rate_endpoint = False

    assert price(backend, "organizer-token") == (Decimal(3), Decimal(18), "assumed_default", "assumed_default")
    assert not any("billing/events" in call for call in backend.calls)  # payment history is never read


@pytest.mark.parametrize("bad", [-1, "free", None, True, 99_999])
def test_an_impossible_price_is_not_believed(bad: object) -> None:
    backend = FakeBackend()
    backend.organizer_rate_endpoint = True
    backend.platform_rate = bad

    assert price(backend, "organizer-token")[2] == "assumed_default"


def test_a_price_that_cannot_be_read_is_assumed_but_a_dead_sign_in_is_not_hidden() -> None:
    backend = FakeBackend()
    backend.failures = {"/api/v1/billing/rate": 503}
    assert price(backend, "organizer-token") == (Decimal(3), Decimal(18), "assumed_default", "assumed_default")

    backend.failures = {"/api/v1/billing/rate": 401}
    with pytest.raises(BackendError, match="failed with 401"):
        price(backend, "organizer-token")


def test_only_active_organizers_can_be_chosen() -> None:
    client = client_for(FakeBackend(), "admin-token")

    assert get_organizer(client, ORGANIZER_ID).label == "Soil Trust"
    assert get_organizer(client, STAFF_ID) is None and get_organizer(client, ADMIN_ID) is None
    assert get_organizer(client, "650000000000000000000077") is None
    assert get_organizer(client, "../profile") is None
    assert [o.label for o in find_organizers(client, "bimal")] == ["Bimal Other"]


@pytest.mark.parametrize(("path", "params"), [
    ("/api/v1/billing/events", None), ("/api/v1/billing/invoices", None), ("/api/v1/billing/pay", None), ("/api/v1/payments/verify", None),
    ("/api/v1/billing/statement.pdf", None), ("/api/v1/events/650000000000000000000001/invitations", None),
    ("/api/users", None), ("/api/users", {"role": "ADMIN"}), ("/api/users/profile/../billing", None), ("/api/v1/audit-logs", None),
])
def test_calls_outside_the_list_are_refused_before_they_are_sent(path: str, params: dict | None) -> None:
    backend = FakeBackend()

    with pytest.raises(BackendError) as error:
        client_for(backend, "admin-token").get(path, params)

    assert error.value.code == "NOT_PERMITTED" and backend.calls == []


@pytest.mark.parametrize(("method", "path", "body"), [
    ("DELETE", "/api/v1/events/650000000000000000000001", None), ("POST", "/api/v1/billing/pay", {}),
    ("POST", "/api/v1/events/650000000000000000000001/invitations/send", {}), ("PATCH", "/api/users/650000000000000000000001", {}),
    ("POST", "/api/users", {"role": "ADMIN", "fullName": "X", "email": "x@example.test"}),
    ("POST", "/api/users", {"role": "SYSTEM_USER", "fullName": "X", "email": "x@example.test", "password": "secret-123"}),
])
def test_changes_outside_the_list_are_refused_before_they_are_sent(method: str, path: str, body: dict | None) -> None:
    backend = FakeBackend()

    with pytest.raises(BackendError) as error:
        client_for(backend, "admin-token").change(method, path, body)

    assert error.value.code == "NOT_PERMITTED" and backend.calls == []
