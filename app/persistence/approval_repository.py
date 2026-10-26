"""MongoDB repository for agent approval records."""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pymongo.collection import Collection

from app.persistence.database import get_mongo_database
from app.schemas.persistence import AgentApproval


class ApprovalRepository:
    """Persist approval requests and their decisions."""

    def __init__(self, collection: Collection | None = None) -> None:
        self.collection = (
            collection
            if collection is not None
            else get_mongo_database()["agent_approvals"]
        )

    def create(
        self,
        thread_id: str,
        approval_type: Literal["PLAN", "PUBLISH"],
        snapshot: dict[str, Any],
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a pending approval record."""
        approval = AgentApproval(
            approval_id=approval_id or str(uuid4()),
            thread_id=thread_id,
            approval_type=approval_type,
            snapshot=snapshot,
        ).model_dump()
        self.collection.insert_one(
            {"_id": approval["approval_id"], **approval}
        )
        return approval

    def get(self, approval_id: str) -> dict[str, Any] | None:
        """Retrieve an approval by its identifier."""
        approval = self.collection.find_one({"approval_id": approval_id})
        if approval is not None:
            approval.pop("_id", None)
        return approval

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decider: str,
    ) -> dict[str, Any]:
        """Persist the decision metadata for an approval."""
        result = self.collection.update_one(
            {"approval_id": approval_id, "status": "pending"},
            {
                "$set": {
                    "status": status,
                    "decider": decider,
                    "decided_at": datetime.now(UTC),
                }
            },
        )
        if result.matched_count != 1:
            raise LookupError(
                f"Pending approval {approval_id!r} does not exist."
            )
        approval = self.get(approval_id)
        if approval is None:
            raise LookupError(
                f"Approval {approval_id!r} could not be retrieved."
            )
        return approval
