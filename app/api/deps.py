"""Sign-in for the agent API: the caller's LGPSM token is checked by asking the backend who it belongs to."""

from dataclasses import dataclass
from typing import Annotated

import httpx
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.schemas.tools import CurrentUser
from app.services.agent_service import AgentService, agent_service
from app.tools.custom.backend import BackendClient, BackendError
from app.tools.custom.user import get_current_user

_bearer = HTTPBearer(auto_error=False, description="The access token of a signed-in LGPSM user")
_CAN_CREATE_EVENTS = ("ADMIN", "ORGANIZER")


@dataclass(frozen=True)
class SignedIn:
    user: CurrentUser
    client: BackendClient


def backend_transport() -> httpx.BaseTransport | None:
    """Replaced by tests; the application uses the network."""
    return None


def get_agent_service() -> AgentService:
    return agent_service


def backend_failure(exc: BackendError) -> HTTPException:
    """The HTTP answer for a backend call that could not be used to serve a request."""
    if exc.code == "UNAUTHORIZED":
        return HTTPException(401, "Your sign-in is no longer valid. Please sign in again.", {"WWW-Authenticate": "Bearer"})
    if exc.code in ("ACCOUNT_INACTIVE", "FORBIDDEN"):
        return HTTPException(403, "This account is not allowed to do that.")
    if exc.code == "RATE_LIMITED":
        return HTTPException(429, "Too many requests. Please wait a moment and try again.")
    return HTTPException(503, "The LGPSM server cannot be reached right now. Please try again.")


def signed_in(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    transport: Annotated[httpx.BaseTransport | None, Depends(backend_transport)],
) -> SignedIn:
    if credentials is None or not credentials.credentials.strip():
        raise HTTPException(401, "Sign in to use the event assistant.", {"WWW-Authenticate": "Bearer"})
    client = BackendClient(credentials.credentials.strip(), transport=transport)
    try:
        user = get_current_user(client)
    except BackendError as exc:
        raise backend_failure(exc) from None
    if user.role not in _CAN_CREATE_EVENTS:
        raise HTTPException(403, "Only administrators and organizers can create events.")
    return SignedIn(user, client)
