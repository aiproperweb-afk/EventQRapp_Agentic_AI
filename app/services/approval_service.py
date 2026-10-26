"""Application service for persisted approval records."""

from typing import Any, Literal

from app.persistence.approval_repository import ApprovalRepository


class ApprovalService:
    """Expose approval persistence without implementing interrupt flows."""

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

    def get(self, approval_id: str) -> dict[str, Any] | None:
        """Retrieve an approval."""
        return self.repository.get(approval_id)

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decider: str,
    ) -> dict[str, Any]:
        """Persist a decision without interrupting or resuming a graph."""
        return self.repository.decide(approval_id, status, decider)
