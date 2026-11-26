"""The one way the agent talks to the LGPSM backend: as the signed-in user, read only, a fixed list of calls, with bounded retries.

The user's token is held in memory for the length of a request. It is never logged, stored, put in graph state or shown in errors.
"""

import re
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import SecretStr

from app.core.config import get_settings
from app.utils.retry import call_with_retries

_TRANSIENT_STATUSES = frozenset({500, 502, 503, 504})
_CODES = {401: "UNAUTHORIZED", 403: "FORBIDDEN", 404: "NOT_FOUND", 429: "RATE_LIMITED"}


_ID = r"[0-9a-fA-F]{24}"
# Every call the agent may make, all reads. Anything else (payments, bills, invitees, invitations, other accounts' data) is refused
# here, before it is sent. A later phase that needs a new call has to add it to this list.
ALLOWED_READS = tuple(
    re.compile(pattern)
    for pattern in (
        r"/api/users/profile", r"/api/v1/categories", r"/api/v1/settings/event-features", r"/api/v1/settings/pricing",
        r"/api/v1/billing/rate", r"/api/users", rf"/api/users/{_ID}", rf"/api/users/{_ID}/rate",
    )
)


def _allowed(path: str, params: dict[str, Any] | None) -> bool:
    if not any(pattern.fullmatch(path) for pattern in ALLOWED_READS):
        return False
    # the user list may only be searched for organizers
    return path != "/api/users" or (params or {}).get("role") == "ORGANIZER"


class BackendError(Exception):
    """A backend call that did not give a usable answer."""

    def __init__(self, code: str, message: str, *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable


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

        def once() -> Any:
            try:
                with httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=self._transport, follow_redirects=False) as client:
                    reply = client.get(path, params=params, headers={"Authorization": f"Bearer {self._token.get_secret_value()}", "Accept": "application/json"})
            except httpx.TimeoutException:
                raise BackendError("TIMEOUT", f"The LGPSM server did not answer in time (GET {path}).", retryable=True) from None
            except httpx.HTTPError as exc:
                raise BackendError("UNAVAILABLE", f"The LGPSM server could not be reached (GET {path}: {type(exc).__name__}).", retryable=True) from None
            return self._read(path, reply)

        extra = {} if self._sleep is None else {"sleep": self._sleep}
        return call_with_retries(once, is_transient=lambda exc: isinstance(exc, BackendError) and exc.retryable, **extra)

    @staticmethod
    def _read(path: str, reply: httpx.Response) -> Any:
        status = reply.status_code
        if status in _TRANSIENT_STATUSES:
            raise BackendError("UNAVAILABLE", f"The LGPSM server had a problem (GET {path}: {status}).", status=status, retryable=True)
        try:
            body = reply.json()
        except ValueError:
            body = None
        if status != 200:
            message = body.get("message") if isinstance(body, dict) else None
            code = body.get("code") if isinstance(body, dict) and status == 403 else None
            raise BackendError(code or _CODES.get(status, "REFUSED"), str(message or f"The request was refused (GET {path}: {status})."), status=status)
        if not isinstance(body, dict) or body.get("success") is not True or "data" not in body:
            raise BackendError("BAD_RESPONSE", f"The LGPSM server's reply to GET {path} was not understood.", status=status)
        return body["data"]
