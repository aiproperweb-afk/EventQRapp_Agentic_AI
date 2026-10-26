"""Shared MongoDB client and database access."""

from functools import lru_cache

from pymongo import MongoClient
from pymongo.database import Database

from app.core.config import get_settings


@lru_cache(maxsize=1)
def get_mongo_client() -> MongoClient:
    """Return the process-wide MongoDB client."""
    return MongoClient(get_settings().mongo_uri)


def get_mongo_database() -> Database:
    """Return the application's MongoDB database."""
    return get_mongo_client()[get_settings().mongo_database_name]
