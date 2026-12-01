"""MongoDB repository for the agent's write records: what it set out to create, so that nothing is created twice.

Records are kept: one that disappears would let the same thing be created again.
"""

from datetime import datetime
from typing import Any, Literal

from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from app.persistence.database import get_mongo_database
from app.schemas.persistence import AgentWrite


class WriteRepository:
    """One record per thing to create, claimed atomically before it is sent."""

    def __init__(self, collection: Collection | None = None) -> None:
        self.collection = collection if collection is not None else get_mongo_database()["agent_writes"]

    def get(self, key: str) -> dict[str, Any] | None:
        record = self.collection.find_one({"_id": key})
        if record is not None:
            record.pop("_id", None)
        return record

    def claim(self, write: AgentWrite) -> Literal["new", "unfinished", "done"]:
        """Make the record of `write` if there is none, or reopen a refused one ("new": nothing of it can be on the platform).

        An existing record is left as it is: "unfinished" (it may have been created) or "done".
        """
        try:
            self.collection.insert_one({"_id": write.key, **write.model_dump()})
            return "new"
        except DuplicateKeyError:
            pass
        reopened = self.collection.update_one(
            {"_id": write.key, "status": "refused"},
            {"$set": {"status": "started", "first_attempt_at": write.first_attempt_at, "last_attempt_at": write.last_attempt_at}},
        )
        if reopened.matched_count:
            return "new"
        record = self.get(write.key)
        return "done" if record and record["status"] == "done" else "unfinished"

    def take_over(self, key: str, *, quiet_since: datetime, now: datetime) -> bool:
        """Claim an unfinished record for another attempt, when its last attempt was at or before `quiet_since`."""
        result = self.collection.update_one(
            {"_id": key, "status": "started", "last_attempt_at": {"$lte": quiet_since}}, {"$set": {"last_attempt_at": now}}
        )
        return result.matched_count == 1

    def sending(self, key: str, now: datetime) -> None:
        """A request for it is about to be sent."""
        self.collection.update_one({"_id": key}, {"$inc": {"attempts": 1}, "$set": {"last_attempt_at": now}})

    def done(self, key: str, result_id: str, now: datetime) -> None:
        self.collection.update_one({"_id": key}, {"$set": {"status": "done", "result_id": result_id, "last_attempt_at": now}})

    def refused(self, key: str, now: datetime) -> None:
        """The platform refused it and nothing was made. A record already done stays done."""
        self.collection.update_one({"_id": key, "status": "started"}, {"$set": {"status": "refused", "last_attempt_at": now}})
