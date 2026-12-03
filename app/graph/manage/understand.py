"""Which task on an existing event a message asks for, and the values it already gives. Rules only: no model sees these messages,
so the names, e-mail addresses and numbers of guests and staff stay between the person and the platform.
"""

import re
from typing import Any

from app.graph.conversation.grounding import EVENT_NOUNS

_NOUN = r"(?:event|" + "|".join(EVENT_NOUNS) + r")s?"
_GUEST = r"(?:guest|invitee|attendee)s?"
_STAFF = r"(?:system[- ]users?|staff(?: members?)?|users?|team members?|volunteers?)"
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w@.])\+?\d[\d -]{8,14}\d(?![\w@])")
# "how do I ..." asks about something; it is answered with words, nothing is changed
_ASKS_HOW = re.compile(r"^\W*(?:how|what|why|when|where|which|who)\b", re.IGNORECASE)
_MAKES = re.compile(rf"\b(?:create|host|organi[sz]e|plan|arrange|launch|set ?up|hold)\b(?P<between>[^.?!]{{0,80}}?)\b{_NOUN}\b", re.IGNORECASE)
_EDIT_VERB = r"(?:change|update|edit|rename|move|reschedule|postpone|prepone|shift|set|modify|correct|replace)"

# the words a person uses for each editable detail, in the order they are looked for
FIELDS: tuple[tuple[str, str], ...] = (
    ("host_name", r"host(?:'s)?(?: name)?|hosted by"),
    ("contact_number", r"(?:contact|phone|mobile)(?: number| no\.?)?"),
    ("start_time", r"start(?:ing)? time"),
    ("end_time", r"end(?:ing)? time|finish time"),
    ("description", r"description"),
    ("category", r"category|(?:event )?type"),
    ("location", r"venue|location|place|address"),
    ("date", r"date"),
    ("start_time", r"time|timing"),
    ("title", r"(?:event )?(?:name|title)"),
)
FIELD_LABELS = {
    "title": "Name", "date": "Date", "start_time": "Start time", "end_time": "End time", "location": "Venue",
    "host_name": "Host", "contact_number": "Contact number", "description": "Description", "category": "Category",
}
_FIELD_WORDS = "|".join(pattern for _, pattern in FIELDS)


# a verb that asks for something stands where a request starts, not inside a name ("a talk on climate change")
_ASKING = (
    r"(?:^\W*|[.!?;,]\s*|\b(?:and|then|also|please|kindly|to|can (?:you|we|i)|could (?:you|we)|would you|will you|let'?s|i want|we want|need|must|should)\s+)"
    r"(?:(?:please|kindly|just|also|now)\s+)*"
)


def _clean(value: str) -> str:
    return value.strip().strip("\"'“”‘’").rstrip(" .,;!").strip()


def changes_in(text: str) -> dict[str, str]:
    """"change the venue to X and the date to 5 May 2031" -> {location: X, date: 5 May 2031}."""
    found: dict[str, str] = {}
    marks: list[tuple[int, int, str]] = []
    # a detail named, then "to" (the old value may be said in between: "from Soil Summit to ...")
    for name, words in FIELDS:
        for match in re.finditer(rf"\b(?:{words})\b(?:\s+(?:of|for|from)\s+.+?)?\s*(?:\bto\b|\bas\b|:|=)\s+", text, re.IGNORECASE):
            if not any(match.start() < end and start < match.end() for start, end, _ in marks):
                marks.append((match.start(), match.end(), name))
    renamed = re.search(rf"\brename\b(?:\s+(?:it|this|that|the|my|{_NOUN}\b))*(?:\s+.+?)??\s+(?:to|as)\s+", text, re.IGNORECASE)
    if renamed and not any(name == "title" for _, _, name in marks):
        marks.append((renamed.start(), renamed.end(), "title"))
    moved = re.search(rf"\b(?:move|reschedule|postpone|prepone|shift)\b(?:\s+(?:it|this|that|the|my|{_NOUN}\b))*(?:\s+.+?)??\s+(?:to|on)\s+(?=\d|next\b|tomorrow\b)", text, re.IGNORECASE)
    if moved and not any(name in ("date", "start_time", "end_time") for _, _, name in marks):
        marks.append((moved.start(), moved.end(), "date"))
    marks.sort()
    for index, (_, end, name) in enumerate(marks):
        stop = marks[index + 1][0] if index + 1 < len(marks) else len(text)
        value = text[end:stop]
        if index + 1 < len(marks):  # the words joining this change to the next
            value = re.sub(rf"(?:[,;.]|\band\b)\s*(?:then\b\s*)?(?:also\b\s*)?(?:{_EDIT_VERB}\b\s*)?(?:(?:the|its)\b\s*)?$", "", value.rstrip(), flags=re.IGNORECASE)
        value = _clean(value)
        if value and name not in found:
            found[name] = value
    return found


def person_in(text: str) -> dict[str, str]:
    """The e-mail address, mobile number and number of people a message gives."""
    values: dict[str, str] = {}
    if email := _EMAIL.search(text):
        values["person_email"] = email[0]
    if phone := _PHONE.search(_EMAIL.sub(" ", text)):
        values["person_phone"] = phone[0].strip()
    if count := re.search(r"\b(?:for|with|admits?)\s+(\d{1,3})\s+(?:people|persons?|guests?|members?)\b|\b(\d{1,3})\s+(?:people|persons)\b", text, re.IGNORECASE):
        values["guest_count"] = count[1] or count[2]
    return values


def _name_after(text: str, lead: str) -> str:
    """A person's name written after `lead` ("add guest Ravi Kumar, ravi@..."), as words starting with a capital."""
    match = re.search(rf"(?:{lead})\s+(?:named\s+|called\s+)?(?P<name>[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*){{0,3}})", text)
    return match["name"] if match and match["name"].lower() not in ("to", "email", "mobile", "phone", "from", "i") else ""


def understand(text: str) -> dict[str, Any] | None:
    """{"action": ..., "values": {...}} for a task on an existing event; None for anything else."""
    text = " ".join((text or "").split())
    if not text or _ASKS_HOW.search(text):
        return None
    lower = text.lower()
    made = _MAKES.search(lower)
    if made and not re.search(rf"\b(?:{_STAFF}|{_GUEST}|session)\b", made["between"]) and not lower.startswith("set the"):
        return None

    def found(action: str, **values: str) -> dict[str, Any]:
        return {"action": action, "values": {k: v for k, v in values.items() if v}}

    def has(pattern: str) -> bool:
        return re.search(pattern, lower) is not None

    if has(r"\bsessions?\b|\bagenda\b|\bspeakers?\b"):
        return None
    # guests: lists and files cannot be taken in the chat yet
    if has(rf"\b(?:upload|import)\b.{{0,30}}\b(?:{_GUEST}|excel|sheet|(?:guest|invitee) list)\b") or has(rf"\badd\b.{{0,20}}\b(?:excel|(?:guest|invitee) list|{_GUEST} list)\b"):
        return found("upload_guests")
    if has(rf"\b(?:remove|delete)\b.{{0,40}}\b{_GUEST}\b"):
        if has(rf"\b(?:all|every)\b.{{0,15}}\b{_GUEST}\b"):
            return found("remove_all_guests")
        return found("remove_guest", person_name=_name_after(text, r"(?i:guest|invitee|attendee|remove|delete)"), **person_in(text))
    if has(r"\bunassign\b") or has(rf"\bremove\b.{{0,40}}\b(?:from\b.{{0,40}}\b{_NOUN}\b.{{0,10}}(?:staff|team)|{_STAFF}\b.{{0,30}}\bfrom\b)"):
        return found("unassign_staff", person_name=_name_after(text, r"(?i:unassign|remove|user|staff|volunteer)"))
    if has(r"\bassign\b") or has(rf"\badd\b.{{0,40}}\b(?:as (?:a )?(?:staff|volunteer)|to\b.{{0,40}}\b{_NOUN}\b.{{0,10}}(?:staff|team))"):
        return found("assign_staff", person_name=_name_after(text, r"(?i:assign|add|user|staff|volunteer)"))
    if has(rf"\b(?:delete|deactivate)\b.{{0,30}}\b{_STAFF}\b"):
        return found("delete_staff")
    if has(rf"\b(?:add|create|register)\b(?:\s+(?:a|an|the|new|my|our|one|another))*\s+(?:{_STAFF})\b"):
        return found("add_staff", person_name=_name_after(text, r"(?i:users?|staff(?: members?)?|team members?|volunteers?)"), **person_in(text))
    if has(rf"\b(?:add|register)\b.{{0,40}}\b{_GUEST}\b") or has(rf"\b{_GUEST}\b.{{0,15}}\badd\b"):
        return found("add_guest", person_name=_name_after(text, r"(?i:guest|invitee|attendee|add)"), **person_in(text))
    if has(rf"{_ASKING}(?:cancel|call off)\b(?:.{{0,60}}\b{_NOUN}\b| (?:it|this|that)\b)"):
        return found("cancel_event")
    if has(rf"{_ASKING}(?:delete|remove)\b.{{0,60}}\b{_NOUN}\b|{_ASKING}delete (?:it|this|that)\b"):
        return found("delete_event")
    # changing an event: an editing word with a detail or an event
    if has(rf"{_ASKING}{_EDIT_VERB}\b") and (has(rf"\b(?:{_FIELD_WORDS})\b") or has(rf"\b{_NOUN}\b") or has(r"\brename\b")):
        return {"action": "edit_event", "values": {}, "changes": changes_in(text)}
    return None
