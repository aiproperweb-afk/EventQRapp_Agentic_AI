"""Application service for agent thread lifecycle operations."""

from typing import Any

from app.persistence.thread_repository import ThreadRepository


class ThreadService:
    """Create and retrieve threads through the persistence boundary."""

    def __init__(self, repository: ThreadRepository | None = None) -> None:
        self.repository = (
            repository if repository is not None else ThreadRepository()
        )

    def create(
        self,
        user_id: str,
        event_id: str | None = None,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a new thread."""
        return self.repository.create(user_id, event_id, thread_id)

    def get(self, thread_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        """Retrieve a thread, optionally checking its owner."""
        return self.repository.get(thread_id, user_id)

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        """The user's threads, newest first."""
        return self.repository.list_for_user(user_id)

    def get_or_create(
        self,
        thread_id: str,
        user_id: str,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        """Get the existing owned thread or create it."""
        return self.repository.get_or_create(thread_id, user_id, event_id)
