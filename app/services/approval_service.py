"""Approval records: one per plan version, decided once.

The graph reaches the records through `current_approvals()`, set for the length of a run like the platform, so that graph state holds
only a reference to a record.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

from app.persistence.approval_repository import ApprovalRepository


class ApprovalService:
    """Open, read and decide approval records."""

    def __init__(self, repository: ApprovalRepository | None = None) -> None:
        self.repository = (
            repository if repository is not None else ApprovalRepository()
        )

    def create(
        self,
        thread_id: str,
        approval_type: Literal["PLAN", "PUBLISH"],
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        """Create an approval snapshot."""
        return self.repository.create(thread_id, approval_type, snapshot)

    def open(self, approval_id: str, thread_id: str, user_id: str, revision: int, plan: dict[str, Any], digest: str) -> dict[str, Any]:
        """The record of this plan version, made if it does not exist; every other undecided version is superseded."""
        record = self.repository.get(approval_id) or self.repository.create(
            thread_id, "PLAN", plan, approval_id, user_id=user_id, revision=revision, digest=digest
        )
        self.repository.supersede_pending(thread_id, keep=approval_id)
        return record

    def get(self, approval_id: str) -> dict[str, Any] | None:
        """Retrieve an approval."""
        return self.repository.get(approval_id)

    def latest(self, thread_id: str) -> dict[str, Any] | None:
        """The newest plan version of a thread."""
        return self.repository.latest(thread_id)

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected", "superseded"],
        decider: str,
    ) -> dict[str, Any]:
        """Decide a pending approval. A decided one cannot be decided again (LookupError)."""
        return self.repository.decide(approval_id, status, decider)


_current: ContextVar[ApprovalService | None] = ContextVar("lgpsm_approvals", default=None)


def current_approvals() -> ApprovalService:
    service = _current.get()
    if service is None:
        raise RuntimeError("No approval store is set for this run.")
    return service


@contextmanager
def use_approvals(service: ApprovalService) -> Iterator[ApprovalService]:
    token = _current.set(service)
    try:
        yield service
    finally:
        _current.reset(token)
