"""What every write tool shares: who is writing, the approval it checks first, and the records that stop repeats.

A write is made as the signed-in user, for a plan that user approved, and sends only the approved snapshot. Errors are one of two:
`ApprovalRequiredError` (there is no approval that allows it) or `BackendError`, which says whether trying again can help
(`retryable`) and whether something may have been created all the same (`may_have_happened`).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ValidationError

from app.core.config import get_settings
from app.graph.review.approvals import cannot_check, require_approval
from app.persistence.write_repository import WriteRepository
from app.schemas.persistence import AgentWrite
from app.schemas.plan import EventPlan
from app.services.approval_service import ApprovalService
from app.services.platform import BackendPlatform
from app.tools.custom.backend import BackendClient, BackendError
from app.utils.idempotency import event_key

Model = TypeVar("Model", bound=BaseModel)


class WriteError(BackendError):
    """A write (or a reading back) the tools would not, or could not, complete."""


def _now() -> datetime:
    return datetime.now(ZoneInfo(get_settings().default_time_zone))


@dataclass(frozen=True)
class Writer:
    """One signed-in user's means of writing, for the length of a request.

    The identity and the token come from the same sign-in (`platform`), never from the conversation or a tool argument.
    """

    platform: BackendPlatform
    approvals: ApprovalService
    records: WriteRepository
    now: Callable[[], datetime] = field(default=_now)

    @property
    def client(self) -> BackendClient:
        return self.platform.client

    @property
    def user_id(self) -> str:
        return self.platform.user.user_id

    def approved_plan(self, thread_id: str, approval_id: str) -> EventPlan:
        """The approved plan, checked by `require_approval`. Every write starts here."""
        exists = self.event_of(thread_id, approval_id) is not None
        if not exists and (reason := cannot_check(self.platform)):
            raise WriteError(
                "PLATFORM_UNREADABLE", f"{reason}. Nothing was sent.", retryable=True,
                may_have_happened=self.event_unanswered(thread_id, approval_id),
            )
        snapshot = require_approval(
            self.approvals, approval_id=approval_id, thread_id=thread_id, user_id=self.user_id, platform=self.platform,
            now=self.now(), event_exists=exists,
        )
        return EventPlan.model_validate(snapshot)

    def event_of(self, thread_id: str, approval_id: str) -> str | None:
        """The id of the event this user's approved plan has created, if it has."""
        record = self.records.get(event_key(approval_id))
        if not record or record["status"] != "done" or (record["user_id"], record["thread_id"]) != (self.user_id, thread_id):
            return None
        return record["result_id"]

    def event_unanswered(self, thread_id: str, approval_id: str) -> bool:
        """Whether this user's plan asked for its event and never learnt whether it was made."""
        record = self.records.get(event_key(approval_id))
        return bool(record) and record["status"] == "started" and (record["user_id"], record["thread_id"]) == (self.user_id, thread_id)

    def created_event(self, thread_id: str, approval_id: str) -> str:
        """As `event_of`, for what can only be done once the event exists."""
        if event_id := self.event_of(thread_id, approval_id):
            return event_id
        raise WriteError("EVENT_NOT_CREATED", "No event has been created for this plan.")

    def record_of(self, key: str, thread_id: str, approval_id: str, index: int | None = None) -> AgentWrite:
        """A fresh record of something about to be created."""
        now = self.now()
        return AgentWrite(
            key=key, approval_id=approval_id, thread_id=thread_id, user_id=self.user_id,
            kind="EVENT" if index is None else "SESSION", index=index, first_attempt_at=now, last_attempt_at=now,
        )


def understood(model: type[Model], data: object, what: str, *, written: bool = False) -> Model:
    """`data` as `model`, or the error for a reply that cannot be used."""
    try:
        return model.model_validate(data)
    except ValidationError:
        raise WriteError("BAD_RESPONSE", f"The LGPSM server's reply about {what} was not understood.", may_have_happened=written) from None
