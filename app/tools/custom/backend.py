"""The one way the agent talks to the LGPSM backend: as the signed-in user, a fixed list of calls, with bounded retries.

The user's token is held in memory for the length of a request. It is never logged, stored, put in graph state or shown in errors.
"""

import logging
import re
import time
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.config import get_settings
from app.core.logging import log_event, path_shape
from app.utils.retry import call_with_retries

log = logging.getLogger("app.tools")
_TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})
_CODES = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 429: "RATE_LIMITED"}


_ID = r"[0-9a-fA-F]{24}"
# Every call the agent may make: these reads and the writes below. Anything else (payments, bills, sending invitations, passwords,
# account settings) is refused here, before it is sent. A new call has to be added to these lists.
ALLOWED_READS = tuple(
    re.compile(pattern)
    for pattern in (
        r"/api/users/profile", r"/api/v1/categories", r"/api/v1/templates", r"/api/v1/settings/event-features", r"/api/v1/settings/pricing",
        r"/api/v1/billing/rate", r"/api/users", rf"/api/users/{_ID}", rf"/api/users/{_ID}/rate",
        # reading back what the agent created (the write tools ask only about the event of the approved plan)
        rf"/api/v1/events/{_ID}", rf"/api/v1/events/{_ID}/sessions",
        # for tasks on an existing event: the person's own events, one event's guests (to find the one to remove) and its staff
        r"/api/v1/events", rf"/api/v1/events/{_ID}/invitees", rf"/api/v1/events/{_ID}/assignments",
    )
)
# post(): what the creation of an approved plan does, create an event and add a session to one.
ALLOWED_WRITES = tuple(re.compile(pattern) for pattern in (r"/api/v1/events", rf"/api/v1/events/{_ID}/sessions"))
# change(): tasks on an existing event, each carried out only after the person confirms it
ALLOWED_CHANGES = tuple(
    (method, re.compile(pattern))
    for method, pattern in (
        ("PATCH", rf"/api/v1/events/{_ID}"), ("PATCH", rf"/api/v1/sessions/{_ID}"),
        ("POST", rf"/api/v1/events/{_ID}/cancel"), ("POST", rf"/api/v1/events/{_ID}/delete"),
        ("POST", rf"/api/v1/events/{_ID}/invitees"), ("DELETE", rf"/api/v1/invitees/{_ID}"),
        ("POST", rf"/api/v1/events/{_ID}/assignments"), ("DELETE", rf"/api/v1/assignments/{_ID}"),
        ("POST", r"/api/users"),
    )
)
# the only things a new account made through the assistant may carry: no password (the platform e-mails one) and no other role
_STAFF_FIELDS = frozenset({"fullName", "email", "phone", "role", "organizerId"})
# a write that got no usable answer for one of these reasons may be sent again at once, when the backend can recognise the repeat
_SEND_AGAIN = frozenset({"TIMEOUT", "UNAVAILABLE"})


def _allowed(path: str, params: dict[str, Any] | None) -> bool:
    if not any(pattern.fullmatch(path) for pattern in ALLOWED_READS):
        return False
    # the user list may only be searched for organizers and for system users
    return path != "/api/users" or (params or {}).get("role") in ("ORGANIZER", "SYSTEM_USER")


class BackendError(Exception):
    """A backend call that did not give a usable answer.

    `retryable`: the same call may succeed later. `may_have_happened`: a write that could nevertheless have been carried out
    (no answer, a server fault, an unreadable reply); False means nothing was created by it.
    """

    def __init__(self, code: str, message: str, *, status: int | None = None, retryable: bool = False, may_have_happened: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.may_have_happened = may_have_happened


class BackendClient:
    def __init__(
        self,
        token: str | SecretStr,
        *,
        base_url: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        settings = get_settings()
        self._token = token if isinstance(token, SecretStr) else SecretStr(token)
        self.base_url = (base_url or str(settings.lgpsm_backend_base_url)).rstrip("/")
        self.timeout = timeout or settings.backend_timeout_seconds
        self._transport = transport
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"BackendClient(base_url={self.base_url!r})"

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """The `data` of a successful reply to GET `path`, one of the allowed reads."""
        if not _allowed(path, params):
            raise BackendError("NOT_PERMITTED", f"The assistant is not permitted to call GET {path}.")
        return self._retrying(lambda: self._send("GET", path, params=params), lambda exc: exc.retryable)

    def post(self, path: str, body: dict[str, Any], *, idempotency_key: str | None = None) -> Any:
        """The `data` of a successful reply to POST `path`, one of the allowed writes.

        Without a key the request is sent once: only the caller can find out whether it is safe to send it again. With an
        `Idempotency-Key` the backend recognises a repeat, so a timeout or server fault is tried again. A 4xx is never repeated.
        """
        if not any(pattern.fullmatch(path) for pattern in ALLOWED_WRITES):
            raise BackendError("NOT_PERMITTED", f"The assistant is not permitted to call POST {path}.")
        if idempotency_key is None:
            return self._send("POST", path, json=body)
        unanswered = False

        def once() -> Any:
            nonlocal unanswered
            try:
                return self._send("POST", path, json=body, headers={"Idempotency-Key": idempotency_key})
            except BackendError as exc:
                # an earlier attempt of this call may have got through, whatever this one was told
                exc.may_have_happened = exc.may_have_happened or unanswered
                unanswered = exc.may_have_happened
                raise

        return self._retrying(once, lambda exc: exc.code in _SEND_AGAIN)

    def change(self, method: str, path: str, body: dict[str, Any] | None = None, *, headers: dict[str, str] | None = None) -> Any:
        """One confirmed change, sent once (never repeated). Returns the reply's `data`, which some of these routes do not send."""
        if not any(method == allowed and pattern.fullmatch(path) for allowed, pattern in ALLOWED_CHANGES):
            raise BackendError("NOT_PERMITTED", f"The assistant is not permitted to call {method} {path}.")
        if path == "/api/users" and ((body or {}).get("role") != "SYSTEM_USER" or set(body or {}) - _STAFF_FIELDS):
            raise BackendError("NOT_PERMITTED", "The assistant may only add system users.")
        request = {} if body is None else {"json": body}
        return self._send(method, path, headers=headers, data_optional=True, **request)

    def _retrying(self, action: Callable[[], Any], again: Callable[[BackendError], bool]) -> Any:
        extra = {} if self._sleep is None else {"sleep": self._sleep}
        return call_with_retries(action, is_transient=lambda exc: isinstance(exc, BackendError) and again(exc), **extra)

    def _send(self, method: str, path: str, *, headers: dict[str, str] | None = None, data_optional: bool = False, **request: Any) -> Any:
        """One request, logged with how long it took and how it ended (never the token, the body or the answer)."""
        started = time.perf_counter()
        try:
            data = self._sent(method, path, headers=headers, data_optional=data_optional, **request)
        except BackendError as exc:
            log_event(log, "backend_call", level=logging.WARNING, method=method, path=path_shape(path), duration_ms=round((time.perf_counter() - started) * 1000), outcome=exc.code, status=exc.status or 0)
            raise
        log_event(log, "backend_call", method=method, path=path_shape(path), duration_ms=round((time.perf_counter() - started) * 1000), outcome="ok")
        return data

    def _sent(self, method: str, path: str, *, headers: dict[str, str] | None = None, data_optional: bool = False, **request: Any) -> Any:
        writing = method != "GET"
        sent = {"Authorization": f"Bearer {self._token.get_secret_value()}", "Accept": "application/json", **(headers or {})}
        try:
            with httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=self._transport, follow_redirects=False) as client:
                reply = client.request(method, path, headers=sent, **request)
        except httpx.TimeoutException:
            raise BackendError(
                "TIMEOUT", f"The LGPSM server did not answer in time ({method} {path}).", retryable=True, may_have_happened=writing
            ) from None
        except httpx.HTTPError as exc:
            raise BackendError(
                "UNAVAILABLE", f"The LGPSM server could not be reached ({method} {path}: {type(exc).__name__}).",
                retryable=True, may_have_happened=writing,
            ) from None
        return self._read(method, path, reply, data_optional)

    @staticmethod
    def _read(method: str, path: str, reply: httpx.Response, data_optional: bool = False) -> Any:
        status, writing = reply.status_code, method != "GET"
        if status in _TRANSIENT_STATUSES:
            raise BackendError(
                "UNAVAILABLE", f"The LGPSM server had a problem ({method} {path}: {status}).", status=status, retryable=True,
                may_have_happened=writing,
            )
        try:
            body = reply.json()
        except ValueError:
            body = None
        # a read answers 200; a creation answers 201
        if status not in ((200, 201) if writing else (200,)):
            message = body.get("message") if isinstance(body, dict) else None
            code = body.get("code") if isinstance(body, dict) and status in (403, 409, 422) else None
            # the same request is already running on the server: worth asking again later, not at once
            running = code == "REQUEST_IN_PROGRESS"
            raise BackendError(
                code or _CODES.get(status, "REFUSED"), str(message or f"The request was refused ({method} {path}: {status})."),
                status=status, retryable=running,
                # only a 4xx proves that nothing was created
                may_have_happened=writing and (running or not 400 <= status < 500),
            )
        if not isinstance(body, dict) or body.get("success") is not True or ("data" not in body and not data_optional):
            raise BackendError(
                "BAD_RESPONSE", f"The LGPSM server's reply to {method} {path} was not understood.", status=status, may_have_happened=writing
            )
        return body.get("data")
