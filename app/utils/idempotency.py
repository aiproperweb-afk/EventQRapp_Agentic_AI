"""Stable keys for the things an approved plan creates: the same approval always gives the same keys.

The event's key is sent to the backend as `Idempotency-Key` (8 to 128 letters, digits or - _ . :). Sessions have no such support
there, so their keys name only the agent's own write records.
"""


def event_key(approval_id: str) -> str:
    return f"lgpsm-agent:event:{approval_id}"


def session_key(approval_id: str, index: int) -> str:
    return f"lgpsm-agent:session:{approval_id}:{index}"
