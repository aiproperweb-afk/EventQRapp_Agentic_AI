"""MongoDB repository for agent runs and per-thread execution locks."""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import uuid4

from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from app.core.config import get_settings
from app.persistence.database import get_mongo_database
from app.schemas.persistence import AgentRun


class ThreadRunConflictError(RuntimeError):
    """Raised when another run is active for the requested thread."""


class RunRepository:
    """Persist run state and atomically guard active thread executions."""

    def __init__(
        self,
        collection: Collection | None = None,
        locks_collection: Collection | None = None,
        lock_ttl_seconds: int | None = None,
    ) -> None:
        self.lock_ttl = timedelta(seconds=lock_ttl_seconds or get_settings().thread_lock_ttl_seconds)
        database = (
            get_mongo_database()
            if collection is None or locks_collection is None
            else None
        )
        self.collection = (
            collection
            if collection is not None
            else database["agent_runs"]
        )
        self.locks_collection = (
            locks_collection
            if locks_collection is not None
            else database["agent_run_locks"]
        )

    def create(
        self,
        thread_id: str,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a run record in the running state."""
        run = AgentRun(
            run_id=run_id or str(uuid4()),
            thread_id=thread_id,
        ).model_dump()
        self.collection.insert_one({"_id": run["run_id"], **run})
        return run

    def get(self, run_id: str) -> dict[str, Any] | None:
        """Retrieve a run by its identifier."""
        run = self.collection.find_one({"run_id": run_id})
        if run is not None:
            run.pop("_id", None)
        return run

    def update(
        self,
        run_id: str,
        status: Literal["running", "waiting", "completed", "failed"],
        *,
        node_trace: list[str] | None = None,
        usage: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Update run status and any available execution details."""
        now = datetime.now(UTC)
        fields: dict[str, Any] = {"status": status, "updated_at": now}
        if node_trace is not None:
            fields["node_trace"] = node_trace
        if usage is not None:
            fields["usage"] = usage
        if status in {"waiting", "completed", "failed"}:
            fields["completed_at"] = now
        update: dict[str, Any] = {"$set": fields}
        if error is not None:
            update["$push"] = {"errors": error}
        result = self.collection.update_one({"run_id": run_id}, update)
        if result.matched_count != 1:
            raise LookupError(f"Agent run {run_id!r} does not exist.")
        run = self.get(run_id)
        if run is None:
            raise LookupError(f"Agent run {run_id!r} could not be retrieved.")
        return run

    def acquire_thread_lock(self, thread_id: str, run_id: str) -> None:
        """Acquire the thread's lock using one atomic MongoDB operation.

        The lock is a lease: one left behind by a process that died can be taken over once it has expired.
        """
        now = datetime.now(UTC)
        try:
            result = self.locks_collection.update_one(
                {
                    "_id": thread_id,
                    "$or": [
                        {"active_run_id": {"$exists": False}},
                        {"active_run_id": None},
                        {"active_run_id": run_id},
                        {"expires_at": {"$lte": now}},
                    ],
                },
                {
                    "$set": {
                        "active_run_id": run_id,
                        "acquired_at": now,
                        "expires_at": now + self.lock_ttl,
                    },
                    "$setOnInsert": {"created_at": now},
                },
                upsert=True,
            )
        except DuplicateKeyError as exc:
            raise ThreadRunConflictError(
                f"Thread {thread_id!r} already has an active run."
            ) from exc
        if result.matched_count == 0 and result.upserted_id is None:
            raise ThreadRunConflictError(
                f"Thread {thread_id!r} already has an active run."
            )

    def is_held(self, thread_id: str) -> bool:
        """Whether a run is working on the thread now."""
        lock = self.locks_collection.find_one({"_id": thread_id})
        return bool(lock and lock.get("active_run_id") and lock["expires_at"] > datetime.now(UTC))

    def release_thread_lock(self, thread_id: str, run_id: str) -> None:
        """Release a lock only when it is still owned by this run."""
        self.locks_collection.update_one(
            {"_id": thread_id, "active_run_id": run_id},
            {
                "$set": {
                    "active_run_id": None,
                    "released_at": datetime.now(UTC),
                }
            },
        )
