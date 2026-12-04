"""MongoDB repository for agent threads."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from app.persistence.database import get_mongo_database
from app.schemas.persistence import AgentThread


class ThreadRepository:
    """Create and retrieve persisted agent threads."""

    def __init__(self, collection: Collection | None = None) -> None:
        self.collection = (
            collection
            if collection is not None
            else get_mongo_database()["agent_threads"]
        )

    def create(
        self,
        user_id: str,
        event_id: str | None = None,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a thread, generating its identifier when needed."""
        thread = AgentThread(
            thread_id=thread_id or str(uuid4()),
            user_id=user_id,
            event_id=event_id,
        ).model_dump()
        self.collection.insert_one({"_id": thread["thread_id"], **thread})
        return thread

    def get(
        self,
        thread_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Retrieve a thread, optionally restricted to its owner."""
        query: dict[str, Any] = {"thread_id": thread_id}
        if user_id is not None:
            query["user_id"] = user_id
        thread = self.collection.find_one(query)
        if thread is not None:
            thread.pop("_id", None)
        return thread

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        """This user's threads, the most recently used first."""
        return list(self.collection.find({"user_id": user_id}).sort("updated_at", -1))

    def get_or_create(
        self,
        thread_id: str,
        user_id: str,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        """Return an owned thread or create it when it does not exist."""
        thread = self.get(thread_id)
        if thread is not None:
            if thread["user_id"] != user_id:
                raise PermissionError("Thread belongs to a different user.")
            return thread
        try:
            return self.create(user_id, event_id, thread_id)
        except DuplicateKeyError:
            thread = self.get(thread_id)
            if thread is None:
                raise
            if thread["user_id"] != user_id:
                raise PermissionError("Thread belongs to a different user.")
            return thread

    def set_event(self, thread_id: str, event_id: str) -> None:
        """The event the thread's conversation created (the latest, when it has made several)."""
        self.collection.update_one({"thread_id": thread_id}, {"$set": {"event_id": event_id}})

    def touch(self, thread_id: str) -> None:
        """Update the thread's modification timestamp."""
        self.collection.update_one(
            {"thread_id": thread_id},
            {"$set": {"updated_at": datetime.now(UTC)}},
        )

    def rename(self, thread_id: str, user_id: str, title: str) -> bool:
        """Set a custom title on a thread owned by `user_id`; returns True if found."""
        result = self.collection.update_one(
            {"thread_id": thread_id, "user_id": user_id},
            {"$set": {"title": title}},
        )
        return result.matched_count > 0

    def delete(self, thread_id: str, user_id: str) -> bool:
        """Delete a thread owned by `user_id`; returns True if a thread was removed."""
        result = self.collection.delete_one({"thread_id": thread_id, "user_id": user_id})
        return result.deleted_count > 0
