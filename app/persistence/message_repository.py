"""MongoDB repository for agent messages."""

from typing import Any, Literal

from pymongo.collection import Collection

from app.persistence.database import get_mongo_database
from app.schemas.persistence import AgentMessage


class MessageRepository:
    """Persist messages and retrieve them in conversation order."""

    def __init__(self, collection: Collection | None = None) -> None:
        self.collection = (
            collection
            if collection is not None
            else get_mongo_database()["agent_messages"]
        )

    def create(
        self,
        thread_id: str,
        content: str,
        role: Literal["system", "user", "assistant", "tool"],
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist one message."""
        message = AgentMessage(
            thread_id=thread_id,
            content=content,
            role=role,
            metadata=metadata or {},
        ).model_dump()
        self.collection.insert_one({"_id": message["message_id"], **message})
        return message

    def list_for_thread(self, thread_id: str) -> list[dict[str, Any]]:
        """Return all messages for a thread in timestamp order."""
        messages = list(
            self.collection.find({"thread_id": thread_id}).sort("timestamp", 1)
        )
        for message in messages:
            message.pop("_id", None)
        return messages
