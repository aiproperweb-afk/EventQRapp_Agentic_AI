"""MongoDB-backed LangGraph checkpoint configuration."""

from langgraph.checkpoint.mongodb import MongoDBSaver

from app.core.config import get_settings
from app.persistence.database import get_mongo_client


def build_checkpointer() -> MongoDBSaver:
    """Build the MongoDB checkpointer used by compiled agent graphs."""
    return MongoDBSaver(
        get_mongo_client(),
        db_name=get_settings().mongo_database_name,
    )
