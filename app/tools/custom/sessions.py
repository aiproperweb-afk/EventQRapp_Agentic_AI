"""Adding the approved plan's sessions to its event, and reading them back.

The backend has no idempotency for sessions, so the agent does not send one it may already have made: it looks at the event's
sessions first (same name and times), claims its own record before sending, sends once, and after an unanswered request waits
before anyone may send it again.
"""

from datetime import timedelta
from typing import Any

from app.schemas.execution import SessionRecord, SessionWritten
from app.schemas.plan import SessionPlan
from app.tools.custom.backend import BackendError
from app.tools.custom.events import EVENTS, utc
from app.tools.custom.writing import WriteError, Writer, understood
from app.utils.idempotency import session_key

# the most the backend lists at once
LIST_LIMIT = 200
# how long an unanswered request may still be running on the server
SETTLE_TIME = timedelta(minutes=2)


def session_payload(session: SessionPlan) -> dict[str, Any]:
    """The body of `createSessionSchema`, with Add Event's entry rules. The platform has no field for a session's description."""
    return {
        "name": session.title,
        "schedule": {"start": utc(session.start), "end": utc(session.end)},
        "accessControl": "ONLY_ONCE",
        "validateAgainstOtherSessions": False,
        "inviteeSource": "NEW_LIST",
        "sourceSessionId": None,
    }


def _read(writer: Writer, event_id: str) -> list[SessionRecord]:
    data = writer.client.get(f"{EVENTS}/{event_id}/sessions", {"limit": LIST_LIMIT})
    if not isinstance(data, list):
        raise WriteError("BAD_RESPONSE", "The LGPSM server's reply about the sessions was not understood.")
    if len(data) >= LIST_LIMIT:
        raise WriteError("TOO_MANY_SESSIONS", "The event has too many sessions to check them all. Check its sessions in the app.")
    # one that cannot be read is an error, not skipped: it might be the one about to be created
    return [understood(SessionRecord, item, "a session") for item in data]


def _find(writer: Writer, event_id: str, wanted: SessionPlan) -> SessionRecord | None:
    """The event's session with the planned name and times. The same name at other times is a conflict, not a match."""
    name = wanted.title.strip().casefold()
    named = [s for s in _read(writer, event_id) if s.name.strip().casefold() == name]
    for session in named:
        if (session.schedule.start, session.schedule.end) == (wanted.start, wanted.end):
            return session
    if named:
        raise WriteError(
            "SESSION_CONFLICT",
            f"The event already has a session called {wanted.title!r} at other times. Nothing was added: check the event's sessions in the app.",
        )
    return None


def create_session(writer: Writer, *, thread_id: str, approval_id: str, index: int) -> SessionWritten:
    """Add session number `index` (from 0) of an approved plan to its event, once. Sessions are made in the plan's order."""
    plan = writer.approved_plan(thread_id, approval_id)
    event_id = writer.created_event(thread_id, approval_id)
    if not 0 <= index < len(plan.sessions):
        raise WriteError("NO_SUCH_SESSION", f"The plan has no session number {index + 1}.")
    wanted, key = plan.sessions[index], session_key(approval_id, index)

    def written(session_id: str, outcome: str) -> SessionWritten:
        return SessionWritten(event_id=event_id, session_id=session_id, index=index, outcome=outcome)

    def recorded() -> SessionWritten | None:
        record = writer.records.get(key)
        return written(record["result_id"], "already_recorded") if record and record["status"] == "done" else None

    def keep(session_id: str, outcome: str) -> SessionWritten:
        writer.records.claim(writer.record_of(key, thread_id, approval_id, index))
        writer.records.done(key, session_id, writer.now())
        return written(session_id, outcome)

    if done := recorded():
        return done
    # the first session made is the entry session, so each waits for the ones before it
    for earlier in range(index):
        record = writer.records.get(session_key(approval_id, earlier))
        if not record or record["status"] != "done":
            raise WriteError("OUT_OF_ORDER", f"Session number {earlier + 1} of the plan has to be created first.")
    if existing := _find(writer, event_id, wanted):
        return keep(existing.session_id, "found")

    claim = writer.records.claim(writer.record_of(key, thread_id, approval_id, index))
    if claim != "new":
        now = writer.now()
        if claim == "done" or not writer.records.take_over(key, quiet_since=now - SETTLE_TIME, now=now):
            if done := recorded():
                return done
            raise WriteError(
                "IN_PROGRESS", "This session was just asked for and may still be on its way. Please try again in a few minutes.",
                retryable=True, may_have_happened=True,
            )
        # the earlier request may have arrived since the list was read
        if existing := _find(writer, event_id, wanted):
            return keep(existing.session_id, "found")
    writer.records.sending(key, writer.now())
    try:
        data = writer.client.post(f"{EVENTS}/{event_id}/sessions", session_payload(wanted))
        session_id = understood(SessionRecord, data, "the new session", written=True).session_id
    except BackendError as exc:
        if not exc.may_have_happened:
            if claim == "new":
                writer.records.refused(key, writer.now())
            raise
        # no usable answer: see whether it was made all the same
        try:
            made = _find(writer, event_id, wanted)
        except BackendError:
            made = None
        if made is None:
            raise
        return keep(made.session_id, "created")
    return keep(session_id, "created")


def get_sessions(writer: Writer, *, thread_id: str, approval_id: str) -> list[SessionRecord]:
    """The sessions of the event this approved plan created, as the platform holds them, earliest first."""
    return _read(writer, writer.created_event(thread_id, approval_id))
