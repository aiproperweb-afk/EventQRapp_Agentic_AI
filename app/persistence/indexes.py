"""Indexes of the agent's own collections (the checkpointer creates its own). Safe to run on every start."""

from pymongo import ASCENDING
from pymongo.database import Database
from pymongo.errors import OperationFailure

from app.core.config import get_settings


def ensure_indexes(database: Database, retention_days: int | None = None) -> None:
    """Thread, run, lock, approval and write ids are each document's _id, so only the lookups need indexes (writes have none)."""
    database["agent_threads"].create_index([("user_id", ASCENDING), ("updated_at", ASCENDING)])
    database["agent_messages"].create_index([("thread_id", ASCENDING), ("timestamp", ASCENDING)])
    # what people typed expires; nothing else does (the approvals and write records are what proves what was made)
    days = retention_days if retention_days is not None else get_settings().message_retention_days
    seconds = days * 86400
    messages = database["agent_messages"]
    try:
        messages.create_index([("timestamp", ASCENDING)], expireAfterSeconds=seconds, name="messages_expire")
    except OperationFailure:
        # the period was changed: the existing index takes the new one
        database.command("collMod", "agent_messages", index={"name": "messages_expire", "expireAfterSeconds": seconds})
    database["agent_runs"].create_index([("thread_id", ASCENDING), ("created_at", ASCENDING)])
    database["agent_runs"].create_index([("run_id", ASCENDING)], unique=True)
    database["agent_threads"].create_index([("thread_id", ASCENDING)], unique=True)
    database["agent_approvals"].create_index([("approval_id", ASCENDING)], unique=True)
    database["agent_approvals"].create_index([("thread_id", ASCENDING), ("status", ASCENDING)])
