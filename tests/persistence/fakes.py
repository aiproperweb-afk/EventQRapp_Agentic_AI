"""Small MongoDB collection fake for persistence unit tests."""

from copy import deepcopy
from threading import RLock
from types import SimpleNamespace
from typing import Any

from pymongo.errors import DuplicateKeyError


class FakeCursor(list[dict[str, Any]]):
    def sort(self, field: str, direction: int) -> "FakeCursor":
        return FakeCursor(
            sorted(self, key=lambda document: document[field], reverse=direction < 0)
        )


class FakeCollection:
    """In-memory subset of the PyMongo collection API used by repositories."""

    def __init__(self) -> None:
        self.documents: dict[Any, dict[str, Any]] = {}
        self.lock = RLock()

    def insert_one(self, document: dict[str, Any]) -> None:
        with self.lock:
            key = document["_id"]
            if key in self.documents:
                raise DuplicateKeyError("duplicate _id")
            self.documents[key] = deepcopy(document)

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        with self.lock:
            for document in self.documents.values():
                if self._matches(document, query):
                    return deepcopy(document)
        return None

    def find(self, query: dict[str, Any]) -> FakeCursor:
        with self.lock:
            return FakeCursor(
                deepcopy(document)
                for document in self.documents.values()
                if self._matches(document, query)
            )

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
    ) -> SimpleNamespace:
        with self.lock:
            matching_key = next(
                (
                    key
                    for key, document in self.documents.items()
                    if self._matches(document, query)
                ),
                None,
            )
            if matching_key is None:
                if not upsert:
                    return SimpleNamespace(matched_count=0, upserted_id=None)
                seed = {
                    key: value
                    for key, value in query.items()
                    if not key.startswith("$") and not isinstance(value, dict)
                }
                seed.update(update.get("$setOnInsert", {}))
                matching_key = seed["_id"]
                if matching_key in self.documents:
                    raise DuplicateKeyError("duplicate _id")
                self.documents[matching_key] = seed
                self._apply_update(self.documents[matching_key], update)
                return SimpleNamespace(matched_count=0, upserted_id=matching_key)

            self._apply_update(self.documents[matching_key], update)
            return SimpleNamespace(matched_count=1, upserted_id=None)

    def delete_one(self, query: dict[str, Any]) -> SimpleNamespace:
        with self.lock:
            key = next((k for k, doc in self.documents.items() if self._matches(doc, query)), None)
            if key is None:
                return SimpleNamespace(deleted_count=0)
            del self.documents[key]
            return SimpleNamespace(deleted_count=1)

    def delete_many(self, query: dict[str, Any]) -> SimpleNamespace:
        with self.lock:
            keys = [k for k, doc in self.documents.items() if self._matches(doc, query)]
            for key in keys:
                del self.documents[key]
            return SimpleNamespace(deleted_count=len(keys))

    @staticmethod
    def _apply_update(
        document: dict[str, Any],
        update: dict[str, Any],
    ) -> None:
        for key, value in update.get("$set", {}).items():
            document[key] = deepcopy(value)
        for key, value in update.get("$inc", {}).items():
            document[key] = document.get(key, 0) + value
        for key, value in update.get("$push", {}).items():
            document.setdefault(key, []).append(deepcopy(value))

    @classmethod
    def _matches(cls, document: dict[str, Any], query: dict[str, Any]) -> bool:
        for key, expected in query.items():
            if key == "$or":
                if not any(cls._matches(document, clause) for clause in expected):
                    return False
            elif isinstance(expected, dict):
                if "$exists" in expected:
                    if (key in document) != expected["$exists"]:
                        return False
                elif "$lte" in expected:
                    if key not in document or not document[key] <= expected["$lte"]:
                        return False
                elif "$in" in expected:
                    if document.get(key) not in expected["$in"]:
                        return False
                else:
                    return False
            elif document.get(key) != expected:
                return False
        return True
