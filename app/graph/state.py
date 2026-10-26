from typing import TypedDict


class ChatState(TypedDict):
    """State used by the currently supported conversation graph."""

    message: str
    response: str
