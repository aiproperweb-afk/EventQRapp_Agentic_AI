"""What each task needs before it can be done: reads the platform and says what to ask next, what to confirm, or why not.

Nothing here writes. A `Confirm` carries the exact calls that will be made, so what is carried out is what was shown. The platform
keeps its own rules (ownership, an event locked after invitations, an ended event); the checks here only say so before asking.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.graph.conversation.platform_match import match_platform_details
from app.graph.manage.understand import FIELD_LABELS
from app.schemas.questions import Option, Question
from app.services.platform import Platform
from app.services.privacy import mask_email
from app.tools.custom.backend import BackendError
from app.tools.custom.writing import WriteError
from app.utils.dates import clock_label, date_choices, read_times, resolve_dates
from app.utils.phone import normalise_phone

EVENTS = "/api/v1/events"
USERS = "/api/users"
SKIP = "SKIP"
# the platform's own limits
TITLE_MAX = 50
GUESTS_MAX = 100
_ID = re.compile(r"^[0-9a-fA-F]{24}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class Ask:
    questions: list[Question]
    note: str = ""


@dataclass(frozen=True)
class Confirm:
    summary: str
    calls: list[dict[str, Any]]
    done: str
    # the words that must be typed to confirm (deleting an event); empty: Yes or No
    typed: str = ""


@dataclass(frozen=True)
class Stop:
    text: str


@dataclass
class Task:
    """One task being worked out: `values` holds what has been said or answered, by question id."""

    action: str
    values: dict[str, str] = field(default_factory=dict)
    changes: dict[str, str] = field(default_factory=dict)
    text: str = ""
    event_id: str | None = None
    # the event this conversation last worked on
    focus: str | None = None


Plan = Ask | Confirm | Stop


def _ask(name: str, header: str, text: str, options: list[tuple[str, str]] | None = None, *, note: str = "", custom: bool = True) -> Ask:
    return Ask([question(name, header, text, options, custom=custom)], note)


def question(name: str, header: str, text: str, options: list[tuple[str, str]] | None = None, *, custom: bool = True) -> Question:
    return Question(
        id=name, header=header, text=text, type="choice" if options else "text", allow_custom=custom,
        options=[Option(value=value, label=label) for value, label in options or []],
    )


def _zone() -> ZoneInfo:
    return ZoneInfo(get_settings().default_time_zone)


def _now() -> datetime:
    return datetime.now(_zone())


def _moment(value: Any) -> datetime:
    return datetime.fromisoformat(str(value)).astimezone(_zone())


def _utc(moment: datetime) -> str:
    return moment.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _day(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y}"


def _period(start: datetime, end: datetime) -> str:
    last = "" if start.date() == end.date() else f"{_day(end)}, "
    return f"{_day(start)}, {clock_label(start.time())} to {last}{clock_label(end.time())}"


def _ref(value: Any) -> str:
    """An id the platform may give filled in ({"_id": ..., ...})."""
    return str((value or {}).get("_id") or "") if isinstance(value, dict) else str(value or "")


def _plain(text: str) -> str:
    return " ".join(str(text or "").casefold().split())


def _read(platform: Platform, path: str, params: dict[str, Any] | None = None) -> Any:
    return platform.client.get(path, params)  # type: ignore[attr-defined]


def _rows(data: Any) -> list[dict[str, Any]]:
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


# -------------------------------------------------------------------------
# which event
# -------------------------------------------------------------------------
def _over(event: dict[str, Any]) -> str:
    """Why an event no longer takes changes, or ""."""
    status = event.get("status")
    if status == "CANCELLED":
        return "has been cancelled"
    if status == "COMPLETED":
        return "is closed"
    end = (event.get("schedule") or {}).get("end")
    return "is over" if end and _moment(end) <= _now() else ""


def _event_label(event: dict[str, Any]) -> str:
    start = (event.get("schedule") or {}).get("start")
    when = f" ({_day(_moment(start))})" if start else ""
    state = " - cancelled" if event.get("status") == "CANCELLED" else ""
    return f"{event.get('title') or 'Untitled'}{when}{state}"


def _named_in(events: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The events whose whole name is written in `text`; where one name holds another, the longer one."""
    plain = _plain(text)
    found = [e for e in events if (title := _plain(e.get("title", ""))) and re.search(rf"(?<!\w){re.escape(title)}(?!\w)", plain)]
    longest = max((len(_plain(e["title"])) for e in found), default=0)
    return [e for e in found if len(_plain(e["title"])) == longest]


def _find_event(task: Task, platform: Platform, verb: str) -> dict[str, Any] | Ask | Stop:
    answer = task.values.get("task_event", "")
    if task.event_id is None and _ID.match(answer):
        task.event_id = answer
    if task.event_id is None:
        events = _rows(_read(platform, EVENTS, {"limit": 200}))
        if not events:
            return Stop("You have no events yet. Say what event you want to create.")
        text = answer or task.text
        # a new name or venue is not the name of the event being changed
        for value in task.changes.values():
            text = text.replace(value, " ")
        matches = _named_in(events, text)
        if answer and not matches:
            matches = [e for e in events if _plain(answer) in _plain(e.get("title", ""))]
        if len(matches) == 1:
            task.event_id = _ref(matches[0])
        elif not matches and not answer and task.focus and any(_ref(e) == task.focus for e in events):
            task.event_id = task.focus
        else:
            choices = matches or events[:15]
            note = f'I found no event called "{answer}".' if answer and not matches else ""
            return _ask("task_event", "Event", f"Which event do you want to {verb}? Pick one, or type its name.", [(_ref(e), _event_label(e)) for e in choices], note=note)
    event = _read(platform, f"{EVENTS}/{task.event_id}")
    if not isinstance(event, dict) or _ref(event) != task.event_id:
        raise WriteError("BAD_RESPONSE", "The LGPSM server answered about a different event.")
    return event


# -------------------------------------------------------------------------
# edit an event
# -------------------------------------------------------------------------
def _field_question(name: str, options: list[tuple[str, str]] | None = None, note: str = "") -> Ask:
    label = FIELD_LABELS[name]
    hint = {"date": " (for example 12 June 2031)", "start_time": " (for example 10:00 AM)", "end_time": " (for example 5:00 PM)"}.get(name, "")
    return _ask(f"new_{name}", label, f"What should the new {label.lower()} be?{hint}", options, note=note)


def _edit(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "change")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    if why := _over(event):
        return Stop(f'"{title}" {why}, so it can no longer be edited.')
    for key, value in task.values.items():
        if key.startswith("new_"):
            task.changes[key[4:]] = value
    if not task.changes:
        chosen = task.values.get("task_field", "")
        if chosen not in FIELD_LABELS:
            return _ask("task_field", "Change", f'What would you like to change in "{title}"?', list(FIELD_LABELS.items()), custom=False)
        return _field_question(chosen)

    schedule = event.get("schedule") or {}
    old_start, old_end = _moment(schedule.get("start")), _moment(schedule.get("end"))
    start_day, end_day = old_start.date(), old_end.date()
    start_time, end_time = old_start.time(), old_end.time()
    body: dict[str, Any] = {}
    lines: list[str] = []
    timed = False
    for name, raw in task.changes.items():
        value = raw.strip()
        if name == "title":
            if not re.search(r"\w", value) or len(value) > TITLE_MAX:
                return _field_question(name, note=f"An event name needs letters or numbers and at most {TITLE_MAX} characters.")
            if value != title:
                body["title"] = value
                lines.append(f"Name: {title} → {value}")
        elif name in ("location", "host_name"):
            if not re.search(r"[^\W\d_]", value):
                return _field_question(name, note="Please give a name, not only numbers.")
            location = event.get("location")
            old = (location.get("address") if isinstance(location, dict) else location) or "" if name == "location" else event.get("hostName") or ""
            if value != old:
                if name == "location":
                    kept = {k: location[k] for k in ("addressDetails", "coordinates") if isinstance(location, dict) and location.get(k)}
                    body["location"] = {**kept, "address": value}
                else:
                    body["hostName"] = value
                lines.append(f"{FIELD_LABELS[name]}: {old or 'none'} → {value}")
        elif name == "contact_number":
            digits = normalise_phone(value)
            if len(digits) < 7:
                return _field_question(name, note="That is not a full phone number.")
            if digits != event.get("contactNumber"):
                body["contactNumber"] = digits
                lines.append(f"Contact number: {event.get('contactNumber') or 'none'} → {digits}")
        elif name == "description":
            if value != event.get("description"):
                body["description"] = value
                lines.append(f"Description → {value}")
        elif name == "category":
            matched, problems = match_platform_details({"category": value}, platform, "")
            if not matched.get("category_id"):
                offered = (problems.get("category") or {}).get("options") or []
                return _field_question(name, [(o["value"], o["label"]) for o in offered], f'"{value}" is not in the list of event types.')
            body["categoryId"] = matched["category_id"]
            if matched.get("subcategory_id"):
                body["subcategoryId"] = matched["subcategory_id"]
            lines.append(f"Category → {matched.get('subcategory') or matched.get('category')}")
        elif name == "date":
            today = _now().date()
            if choices := date_choices(value, today):
                return _field_question(name, choices, "That date could mean more than one day.")
            resolved = resolve_dates(value, today)
            if resolved is None:
                return _field_question(name, note=f'I could not read "{value}" as a date.')
            length = old_end.date() - old_start.date()
            start_day = resolved.start
            end_day = resolved.end if resolved.end != resolved.start else resolved.start + length
            timed = True
        elif name in ("start_time", "end_time"):
            times = read_times(value)
            if unclear := times.unclear.get("start") or times.unclear.get("end"):
                return _field_question(name, [(f"{t:%H:%M}", clock_label(t)) for t in unclear], "Is that in the morning or the evening?")
            first, second = times.start, times.end
            if first is None and second is None:
                return _field_question(name, note=f'I could not read "{value}" as a time.')
            if first and second:  # "10am to 4pm" gives both
                start_time, end_time = first, second
            elif name == "start_time":
                start_time = first or second
            else:
                end_time = second or first
            timed = True

    calls: list[dict[str, Any]] = []
    sessions_moved: list[str] = []
    if timed:
        start = datetime.combine(start_day, start_time, tzinfo=_zone())
        end = datetime.combine(end_day, end_time, tzinfo=_zone())
        if end <= start:
            name = "end_time" if "end_time" in task.changes or "start_time" in task.changes else "date"
            return _field_question("end_time" if name == "end_time" else name, note=f"The event would end ({_period(start, end)}) before it starts.")
        if (start, end) != (old_start, old_end):
            if start != old_start and start <= _now():
                return _field_question("date" if "date" in task.changes else "start_time", note="The event cannot be moved into the past.")
            body["schedule"] = {"start": _utc(start), "end": _utc(end)}
            lines.append(f"When: {_period(old_start, old_end)} → {_period(start, end)}")
            sessions = _rows(_read(platform, f"{EVENTS}/{task.event_id}/sessions", {"limit": 100}))
            for session in sessions:
                held = session.get("schedule") or {}
                was_start, was_end = _moment(held.get("start")), _moment(held.get("end"))
                if len(sessions) == 1 and (was_start, was_end) == (old_start, old_end):
                    new_start, new_end = start, end
                else:  # each session keeps its place relative to the start of the event
                    new_start, new_end = was_start + (start - old_start), was_end + (start - old_start)
                if new_start < start or new_end > end:
                    return Stop(
                        f'I cannot make that change: the session "{session.get("name")}" would fall outside the new event times. '
                        "Open the event, choose Edit Event and change the sessions there."
                    )
                if (new_start, new_end) != (was_start, was_end):
                    calls.append({"method": "PATCH", "path": f"/api/v1/sessions/{_ref(session)}", "body": {"schedule": {"start": _utc(new_start), "end": _utc(new_end)}}})
                    sessions_moved.append(f"  {session.get('name')}: {_period(new_start, new_end)}")
    if not body:
        return Stop(f'"{title}" already has those details, so there is nothing to change.')
    if sessions_moved:
        lines += ["Sessions move with it:", *sessions_moved]
    update = {"method": "PATCH", "path": f"{EVENTS}/{task.event_id}", "body": body}
    if event.get("updatedAt"):
        update["headers"] = {"If-Match": str(event["updatedAt"])}
    return Confirm(
        summary=f'Change "{title}":\n' + "\n".join(lines),
        calls=[update, *calls],
        done=f'Done. "{body.get("title", title)}" is updated.',
    )


# -------------------------------------------------------------------------
# cancel and delete an event
# -------------------------------------------------------------------------
def _cancel(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "cancel")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    if why := _over(event):
        return Stop(f'"{title}" {why}, so it cannot be cancelled.' + ("" if why == "has been cancelled" else " It can be deleted instead."))
    schedule = event.get("schedule") or {}
    return Confirm(
        summary=f'Cancel "{title}" ({_period(_moment(schedule.get("start")), _moment(schedule.get("end")))})?\nThis cannot be undone. Guests who were invited are told that it is cancelled.',
        calls=[{"method": "POST", "path": f"{EVENTS}/{task.event_id}/cancel", "body": {}}],
        done=f'Done. "{title}" is cancelled.',
    )


def _delete(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "delete")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or ""
    if not _over(event):
        return Stop(f'Only an event that is over or cancelled can be deleted. To delete "{title}", cancel it first: say "cancel {title} event".')
    return Confirm(
        summary=f'Delete "{title}" permanently?\nThe event and its guests, sessions, check-ins and staff assignments are removed for good. Payments and invoices are kept.',
        calls=[{"method": "POST", "path": f"{EVENTS}/{task.event_id}/delete", "body": {"confirmTitle": title}}],
        done=f'Done. "{title}" was deleted.',
        typed=title,
    )


# -------------------------------------------------------------------------
# guests
# -------------------------------------------------------------------------
def _contact_questions(task: Task, *, phone_label: str = "Mobile number") -> tuple[list[Question], str]:
    """The e-mail and mobile questions still open, and why."""
    values = task.values
    questions, notes = [], []
    if (email := values.get("person_email")) not in (None, SKIP) and not _EMAIL.match(email.strip()):
        notes.append("That e-mail address is not complete.")
        del values["person_email"]
    if (phone := values.get("person_phone")) not in (None, SKIP) and len(normalise_phone(phone)) < 10:
        notes.append("A mobile number needs 10 digits.")
        del values["person_phone"]
    if "person_email" not in values:
        questions.append(question("person_email", "E-mail", "E-mail address?", [(SKIP, "No e-mail")]))
    if "person_phone" not in values:
        questions.append(question("person_phone", "Mobile", f"{phone_label}?", [(SKIP, "No mobile number")]))
    return questions, " ".join(notes)


def _add_guest(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "add a guest to")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    if why := _over(event):
        return Stop(f'"{title}" {why}, so guests cannot be added.')
    values = task.values
    questions: list[Question] = []
    if not values.get("person_name", "").strip():
        questions.append(question("person_name", "Guest name", "What is the guest's name?"))
    contact, note = _contact_questions(task)
    questions += contact
    count = values.get("guest_count", "")
    if not (count.isdigit() and 1 <= int(count) <= GUESTS_MAX):
        if count:
            note = f"{note} No of Guests must be a whole number from 1 to {GUESTS_MAX}.".strip()
        values.pop("guest_count", None)
        questions.append(question("guest_count", "No of Guests", "How many people does this guest's QR code admit?", [("1", "1"), ("2", "2")]))
    if questions:
        return Ask(questions, note)
    email = "" if values["person_email"] == SKIP else values["person_email"].strip().lower()
    phone = "" if values["person_phone"] == SKIP else normalise_phone(values["person_phone"])
    # a print-only event sends nothing, so there both are optional (the server applies the same rule)
    if not (email or phone) and event.get("invitationType") != "PRINT":
        del values["person_email"], values["person_phone"]
        return Ask(_contact_questions(task)[0], "A guest needs an e-mail address or a mobile number.")
    name = " ".join(values["person_name"].split())[:100]
    body = {"name": name, "guestCount": int(values["guest_count"]), **({"email": email} if email else {}), **({"mobile": phone} if phone else {})}
    return Confirm(
        summary=f'Add this guest to "{title}":\nName: {name}\nE-mail: {email or "none"}\nMobile: {phone or "none"}\nNo of Guests: {values["guest_count"]}\nNo invitation is sent.',
        calls=[{"method": "POST", "path": f"{EVENTS}/{task.event_id}/invitees", "body": body}],
        done=f'Done. {name} is on the guest list of "{title}". Send the invitation from Invitees Management when you are ready.',
    )


def _guest_label(guest: dict[str, Any]) -> str:
    mobile = str(guest.get("mobile") or "")
    parts = [guest.get("name") or "Guest", mask_email(guest.get("email") or ""), f"mobile ending {mobile[-4:]}" if mobile else ""]
    return " · ".join(filter(None, parts))


def _remove_guest(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "remove a guest from")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    values = task.values
    wanted = (values.get("person_email") or values.get("person_phone") or values.get("person_name") or "").strip()
    if not wanted:
        return _ask("person_name", "Guest", "Which guest? Type their name, e-mail or mobile number.")
    guests = _rows(_read(platform, f"{EVENTS}/{task.event_id}/invitees", {"search": wanted, "limit": 20}))
    picked = next((g for g in guests if _ref(g) == values.get("guest_pick")), None)
    if picked is None and len(guests) == 1:
        picked = guests[0]
    if picked is None:
        if not guests:
            for name in ("person_name", "person_email", "person_phone"):
                values.pop(name, None)
            return _ask("person_name", "Guest", "Which guest? Type their name, e-mail or mobile number.", note=f'No guest of "{title}" matches "{wanted}".')
        return _ask("guest_pick", "Guest", "Which of these guests?", [(_ref(g), _guest_label(g)) for g in guests], custom=False)
    return Confirm(
        summary=f'Remove this guest from "{title}"?\n{_guest_label(picked)}\nA guest who was already invited is set aside and their pass stops working. No message is sent to them.',
        calls=[{"method": "DELETE", "path": f"/api/v1/invitees/{_ref(picked)}"}],
        done=f'Done. {picked.get("name") or "The guest"} is removed from "{title}".',
    )


# -------------------------------------------------------------------------
# staff
# -------------------------------------------------------------------------
def _add_staff(task: Task, platform: Platform) -> Plan:
    values = task.values
    organizer: dict[str, str] = {}
    if platform.user.role == "ADMIN":  # type: ignore[union-attr]
        chosen = values.get("task_organizer", "")
        if not _ID.match(chosen):
            found = platform.find_organizers(chosen) if chosen else None
            if found and len(found) == 1:
                chosen = values["task_organizer"] = found[0].user_id
            else:
                note = f'I found no organizer matching "{chosen}".' if chosen and not found else ""
                return _ask("task_organizer", "Organizer", "Which organizer is this system user for? Type a name or e-mail.", [(o.user_id, o.label) for o in (found or [])[:10]], note=note)
        organizer = {"organizerId": chosen}
    questions: list[Question] = []
    if len(values.get("person_name", "").strip()) < 2:
        questions.append(question("person_name", "Full name", "What is their full name?"))
    note = ""
    if (email := values.get("person_email")) is not None and not _EMAIL.match(email.strip()):
        note = "That e-mail address is not complete."
        del values["person_email"]
    if "person_email" not in values:
        questions.append(question("person_email", "E-mail", "Their e-mail address? Their sign-in details are sent there."))
    if (phone := values.get("person_phone")) not in (None, SKIP) and len(normalise_phone(phone)) < 10:
        note = f"{note} A mobile number needs 10 digits.".strip()
        del values["person_phone"]
    if "person_phone" not in values:
        questions.append(question("person_phone", "Mobile", "Their mobile number?", [(SKIP, "No mobile number")]))
    if questions:
        return Ask(questions, note)
    name, email = " ".join(values["person_name"].split())[:120], values["person_email"].strip().lower()
    phone = "" if values["person_phone"] == SKIP else normalise_phone(values["person_phone"])
    body = {"fullName": name, "email": email, "role": "SYSTEM_USER", **({"phone": phone} if phone else {}), **organizer}
    return Confirm(
        summary=f"Add this system user:\nName: {name}\nE-mail: {email}\nMobile: {phone or 'none'}\nThe platform e-mails them their sign-in details; I never see a password.",
        calls=[{"method": "POST", "path": USERS, "body": body}],
        done=f'Done. {name} is added as a system user. To give them an event, say "assign {name} to" and the event\'s name.',
    )


def _matching(people: list[tuple[str, str, str]], wanted: str) -> list[tuple[str, str, str]]:
    """(id, name, e-mail) entries the typed words fit."""
    plain = _plain(wanted)
    return [p for p in people if plain and (plain in _plain(p[1]) or plain == _plain(p[2]))]


def _pick(task: Task, people: list[tuple[str, str, str]], text: str) -> tuple[str, str, str] | Ask:
    chosen = task.values.get("staff_pick", "")
    if found := next((p for p in people if p[0] == chosen), None):
        return found
    wanted = chosen or task.values.get("person_email") or task.values.get("person_name") or ""
    matches = _matching(people, wanted) or [p for p in people if _plain(p[1]) and _plain(p[1]) in _plain(task.text)]
    if len(matches) == 1:
        return matches[0]
    note = f'I found nobody matching "{wanted}".' if wanted and not matches else ""
    return _ask("staff_pick", "System user", text, [(p[0], f"{p[1]} · {mask_email(p[2])}".rstrip(" ·")) for p in (matches or people)[:20]], note=note)


def _person(row: dict[str, Any]) -> tuple[str, str, str]:
    return _ref(row), str(row.get("fullName") or "System user"), str(row.get("email") or "")


def _assign(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "assign staff to")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    if why := _over(event):
        return Stop(f'"{title}" {why}, so staff cannot be assigned to it.')
    params: dict[str, Any] = {"role": "SYSTEM_USER", "limit": 100}
    if platform.user.role == "ADMIN":  # type: ignore[union-attr]
        params["organizerId"] = _ref(event.get("organizerId"))
    assigned = {_ref(a.get("userId")) for a in _rows(_read(platform, f"{EVENTS}/{task.event_id}/assignments"))}
    everyone = [_person(row) for row in _rows(_read(platform, USERS, params))]
    people = [p for p in everyone if p[0] not in assigned]
    if not people:
        return Stop(f'{"Every system user is already assigned to" if everyone else "There are no system users yet to assign to"} "{title}". To add one, say "add a system user".')
    person = _pick(task, people, f'Who should work at "{title}"?')
    if isinstance(person, Ask):
        return person
    return Confirm(
        summary=f'Assign {person[1]} to "{title}", for all of its sessions?',
        calls=[{"method": "POST", "path": f"{EVENTS}/{task.event_id}/assignments", "body": {"userId": person[0], "sessionIds": []}}],
        done=f'Done. {person[1]} is assigned to "{title}" and can check guests in with the mobile app.',
    )


def _unassign(task: Task, platform: Platform) -> Plan:
    event = _find_event(task, platform, "unassign staff from")
    if not isinstance(event, dict):
        return event
    title = event.get("title") or "the event"
    rows = _rows(_read(platform, f"{EVENTS}/{task.event_id}/assignments"))
    # the person's id is asked for and matched; the assignment is what gets removed
    held = {_ref(a.get("userId")): _ref(a) for a in rows}
    people = [_person(a["userId"]) for a in rows if isinstance(a.get("userId"), dict)]
    if not people:
        return Stop(f'Nobody is assigned to "{title}".')
    person = _pick(task, people, f'Who should be removed from "{title}"?')
    if isinstance(person, Ask):
        return person
    return Confirm(
        summary=f'Remove {person[1]} from "{title}"? Their account stays; they can no longer check guests in at this event.',
        calls=[{"method": "DELETE", "path": f"/api/v1/assignments/{held[person[0]]}"}],
        done=f'Done. {person[1]} no longer works at "{title}".',
    )


# tasks the chat cannot do yet: said plainly, with the way to do them
UNSUPPORTED = {
    "upload_guests": "To add many guests from a file, press the paperclip in this chat on the website and attach your Excel list, or open Invitees Management, choose the event and press Add Invitees. I can also add guests one at a time: say \"add a guest\".",
    "remove_all_guests": "I remove one guest at a time. To remove many, open Invitees Management, tick the guests and remove them there.",
    "delete_staff": "I cannot delete a user's account yet. Open User Management to do it. I can remove someone from an event: say \"unassign\" and their name.",
}
_PLANNERS: dict[str, Callable[[Task, Platform], Plan]] = {
    "edit_event": _edit, "cancel_event": _cancel, "delete_event": _delete, "add_guest": _add_guest, "remove_guest": _remove_guest,
    "add_staff": _add_staff, "assign_staff": _assign, "unassign_staff": _unassign,
}


def plan_task(task: Task, platform: Platform) -> Plan:
    """The next thing to do for a task. Reads only."""
    if task.action in UNSUPPORTED:
        return Stop(UNSUPPORTED[task.action])
    if platform.user is None:
        return Stop("Sign in to do this: I act on your events as you.")
    try:
        return _PLANNERS[task.action](task, platform)
    except BackendError as exc:
        # a sign-in that stopped working ends the request
        if exc.code in ("UNAUTHORIZED", "ACCOUNT_INACTIVE"):
            raise
        return Stop(f"I could not read what this needs from the server, so nothing was changed. {exc.message}")
