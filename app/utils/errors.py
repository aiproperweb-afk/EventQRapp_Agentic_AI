"""Errors the agent service raises for its callers."""


class PersistenceUnavailableError(RuntimeError):
    """The agent database cannot be reached or is not configured."""


class AnswerError(ValueError):
    """Answers that do not fit what the conversation is asking; `waiting` is False when it is not asking anything."""

    def __init__(self, message: str, waiting: bool) -> None:
        super().__init__(message)
        self.waiting = waiting
