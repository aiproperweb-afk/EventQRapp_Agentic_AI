"""Errors the agent service raises for its callers."""


class PersistenceUnavailableError(RuntimeError):
    """The agent database cannot be reached or is not configured."""
