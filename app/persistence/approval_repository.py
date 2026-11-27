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
        *,
        user_id: str = "",
        revision: int = 1,
        digest: str = "",
    ) -> dict[str, Any]:
        """Create a pending approval record."""
        approval = AgentApproval(
            approval_id=approval_id or str(uuid4()),
            thread_id=thread_id,
            approval_type=approval_type,
            snapshot=snapshot,
            user_id=user_id,
            revision=revision,
            digest=digest,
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

    def latest(self, thread_id: str) -> dict[str, Any] | None:
        """The thread's record with the highest revision."""
        records = list(self.collection.find({"thread_id": thread_id}).sort("revision", -1))
        if not records:
            return None
        records[0].pop("_id", None)
        return records[0]

    def supersede_pending(self, thread_id: str, keep: str) -> None:
        """Mark every undecided record of the thread, except `keep`, as replaced."""
        for record in list(self.collection.find({"thread_id": thread_id}).sort("revision", 1)):
            if record["approval_id"] != keep and record["status"] == "pending":
                self.collection.update_one(
                    {"approval_id": record["approval_id"], "status": "pending"},
                    {"$set": {"status": "superseded", "decided_at": datetime.now(UTC)}},
                )

    def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected", "superseded"],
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
