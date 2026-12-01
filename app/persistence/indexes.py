"""Indexes of the agent's own collections (the checkpointer creates its own). Safe to run on every start."""

from pymongo import ASCENDING
from pymongo.database import Database


def ensure_indexes(database: Database) -> None:
    """Thread, run, lock, approval and write ids are each document's _id, so only the lookups need indexes (writes have none)."""
    database["agent_threads"].create_index([("user_id", ASCENDING), ("updated_at", ASCENDING)])
    database["agent_messages"].create_index([("thread_id", ASCENDING), ("timestamp", ASCENDING)])
    database["agent_runs"].create_index([("thread_id", ASCENDING), ("created_at", ASCENDING)])
    database["agent_runs"].create_index([("run_id", ASCENDING)], unique=True)
    database["agent_threads"].create_index([("thread_id", ASCENDING)], unique=True)
    database["agent_approvals"].create_index([("approval_id", ASCENDING)], unique=True)
    database["agent_approvals"].create_index([("thread_id", ASCENDING), ("status", ASCENDING)])
