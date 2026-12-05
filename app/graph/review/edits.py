"""Turns what the user asks to change into a typed patch. Rules only: no model, and nothing is guessed.

A named detail with a value changes it; a named detail alone is asked again; anything else is reported as not understood. A value that
could be read two ways becomes a question with the readings.
"""

import re
from datetime import date
from typing import Any

from app.graph.conversation.answers import read_answer
from app.graph.conversation.grounding import read_by_rules, session_count_in
from app.schemas.approval import PlanPatch

# what is cleared when a detail is asked again
CLEARS: dict[str, dict[str, Any]] = {
    "organizer": {"organizer_name": None, "organizer_id": None},
    "title": {"title": None},
    "category": {"category": None, "subcategory": None, "category_id": None, "subcategory_id": None},
    "subcategory": {"subcategory": None, "subcategory_id": None},
    "date": {"date": None},
    "start_time": {"start_time": None},
    "end_time": {"end_time": None, "ends_next_day": False},
    "location": {"location": None},
    "host_name": {"host_name": None},
    "contact_number": {"contact_number": None},
    "invitation_type": {"invitation_type": None},
    "card": {"card_choice": None, "card_id": None, "card_name": None},
    "rsvp": {"rsvp": None, "rsvp_last_date": None},
    "rsvp_last_date": {"rsvp_last_date": None},
    "food": {"food": None, "food_options": []},
    "food_options": {"food_options": []},
    "session_choice": {
        "session_choice": None, "sessions": [], "session_count": None, "sessions_suggestion": None, "suggested_session_names": [],
        "session_order_confirmed": False,
    },
    "sessions": {"sessions": [], "sessions_suggestion": None, "suggested_session_names": [], "session_order_confirmed": False},
    "expected_guests": {"expected_guests": None, "expected_guests_skipped": False},
    "description": {"description": None, "description_choice": None, "description_suggestion": None},
}

# the words people use for each detail; the longer wordings come first
_WORDS: tuple[tuple[str, str], ...] = (
    ("rsvp_last_date", r"(?:rsvp(?: last| closing)? date|rsvp deadline|last date to (?:respond|rsvp))"),
    ("food_options", r"food (?:choices|options)"),
    ("food", r"food(?: preference)?(?: question)?"),
    ("rsvp", r"rsvp"),
    ("card", r"(?:invitation )?(?:card|template)(?: design)?"),
    ("title", r"(?:event )?(?:name|title)"),
    ("category", r"(?:event )?(?:type|category)"),
    ("subcategory", r"(?:kind|sub ?category)"),
    ("start_time", r"start(?:ing)?(?: time)?"),
    ("end_time", r"(?:end(?:ing)?|finish)(?: time)?"),
    ("times", r"times?|timings?"),
    ("date", r"(?:event )?(?:date|day)"),
    ("location", r"(?:venue|location|place|city)"),
    ("host_name", r"host(?: name)?"),
    ("contact_number", r"(?:contact|phone|mobile)(?: number)?"),
    ("invitation_type", r"invitations?(?: type)?"),
    ("session_choice", r"sessions?(?: list)?"),
    ("expected_guests", r"(?:(?:expected )?(?:number of )?guests?(?: count)?)"),
    ("description", r"description"),
    ("organizer", r"organi[sz]er"),
)
_ANY = "|".join(f"(?:{words})" for _, words in _WORDS)
_PLEASE = r"(?:please\s+|can you\s+|could you\s+|i want to\s+|let'?s\s+)?"
_VERB = r"(?:change|set|update|edit|make|move|switch|correct|fix)"
_NAMED = rf"(?:the\s+|my\s+|its\s+)?(?:event(?:'s)?\s+)?(?P<detail>{_ANY})"
_AGAIN = re.compile(rf"^{_PLEASE}(?:(?:{_VERB}|redo|pick another|choose another|ask(?: me)?(?: about)?)\s+)?{_NAMED}(?:\s+again)?$", re.IGNORECASE)
_SETS = re.compile(rf"^{_PLEASE}(?:{_VERB}\s+)?{_NAMED}\s*(?:to|as|:|=|should be|will be|is now|is)\s+(?P<value>.+)$", re.IGNORECASE | re.DOTALL)
_RENAME = re.compile(rf"^{_PLEASE}(?:rename(?:\s+(?:it|the event))?\s+to|call (?:it|the event))\s+(?P<value>.+)$", re.IGNORECASE)
_RENAME_AGAIN = re.compile(rf"^{_PLEASE}rename(?:\s+(?:it|the event))?$", re.IGNORECASE)
_BEGINS = re.compile(rf"^{_PLEASE}(?:(?:make )?(?:it|the event)\s+)?(?P<verb>starts?|begins?|ends?|finish(?:es)?)\s+(?:it\s+)?(?:at|by)\s+(?P<value>.+)$", re.IGNORECASE)
_MOVE = re.compile(rf"^{_PLEASE}(?:move|shift|postpone|reschedule)(?:\s+(?:it|the event))?\s+to\s+(?P<value>.+)$", re.IGNORECASE)
_OFF = re.compile(rf"^{_PLEASE}(?:no|without|remove|drop|skip|disable|turn off|switch off)\s+(?:the\s+|an?\s+)?(?P<what>rsvp|food(?: preference| question)?|description)(?:\s+off)?$", re.IGNORECASE)
_ON = re.compile(rf"^{_PLEASE}(?:add|enable|turn on|switch on|ask for|collect|with)\s+(?:the\s+|an?\s+)?(?P<what>rsvp|food(?: preference)?)$", re.IGNORECASE)
_KIND = re.compile(rf"^{_PLEASE}(?:make|switch)\s+(?:it|them|the invitations?)\s+(?:to\s+)?(?P<value>(?:digital|print(?:ed)?|both)\b.*)$", re.IGNORECASE)
_NEGATED = re.compile(r"^\W*(?:don'?t|do not|never|no need to)\b", re.IGNORECASE)
# (a list has times in it; "sessions to 3" is a number of sessions)
_SESSION_LIST = re.compile(
    r"(?:^|\b(?:change|set|update)\s+(?:the\s+)?)sessions?\s*(?::|to\b)\s*(?P<value>(?=.*\d\s*(?:[ap]\.?m|:\d\d|[-–]\s*\d)).+)$", re.IGNORECASE | re.DOTALL
)
_A_NUMBER = re.compile(r"(?P<number>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)(?:\s+sessions?)?", re.IGNORECASE)
_SPLIT = re.compile(
    rf"\s*(?:;|\n|\band also\b|\balso\b|\bthen\b)\s*"
    rf"|\s*(?:,|\.|\band\b)\s+(?=(?:please\s+)?(?:{_VERB}|rename|call|remove|drop|disable|enable|turn|add|start|begin|end|finish|no\s+(?:rsvp|food|description))\b"
    rf"|(?:the\s+)?(?:{_ANY})\s+(?:to|as|:|=)\s)",
    re.IGNORECASE,
)
# what a plain sentence may change; the type is changed only by naming it ("change the type to ...")
_FROM_A_SENTENCE = (
    "title", "date", "start_time", "end_time", "location", "host_name", "contact_number", "invitation_type", "rsvp", "rsvp_last_date",
    "food", "food_options", "expected_guests", "session_count", "session_choice", "sessions", "description", "description_choice",
)


def detail_named(words: str) -> str:
    return next(name for name, pattern in _WORDS if re.fullmatch(pattern, words, re.IGNORECASE))


class _Reading:
    def __init__(self, current: dict[str, Any], today: date) -> None:
        self.current, self.today = current, today
        self.changes: dict[str, Any] = {}
        self.reopen: list[str] = []
        self.candidates: dict[str, dict[str, Any]] = {}
        self.not_understood: list[str] = []

    def again(self, *names: str) -> None:
        self.reopen.extend(names)

    def answer(self, name: str, value: str) -> None:
        """A new value for one detail, read like the answer to its question."""
        value = value.strip().strip("\"'").rstrip(".!")
        update, unclear = read_answer(name, value, {**self.current, **self.changes}, self.today)
        self.changes.update(update)
        if unclear:
            # the old value no longer stands: the new one is asked about
            self.reopen.append(name)
            self.candidates[name] = unclear
        elif name == "rsvp" and update.get("rsvp") is False:
            self.changes["rsvp_last_date"] = None
        elif name == "food" and update.get("food") is False:
            self.changes["food_options"] = []
        elif name == "food_options":
            self.changes["food"] = True

    def clause(self, text: str) -> None:
        clause = text.strip().strip(".!")
        if not clause:
            return
        if _NEGATED.match(clause):
            self.not_understood.append(clause)
            return
        if found := _OFF.match(clause):
            what = found["what"].split()[0].lower()
            self.answer(what, "none" if what == "description" else "no")
        elif found := _ON.match(clause):
            self.answer(found["what"].split()[0].lower(), "yes")
        elif found := _KIND.match(clause):
            self.answer("invitation_type", found["value"])
        elif found := _RENAME.match(clause):
            self.answer("title", found["value"])
        elif _RENAME_AGAIN.match(clause):
            self.again("title")
        elif found := _BEGINS.match(clause):
            self.answer("start_time" if found["verb"].lower().startswith(("start", "begin")) else "end_time", found["value"])
        elif found := _AGAIN.match(clause):
            name = detail_named(found["detail"])
            self.again(*(("start_time", "end_time") if name == "times" else (name,)))
        elif found := _SETS.match(clause):
            self._set(detail_named(found["detail"]), found["value"])
        elif (found := _MOVE.match(clause)) and read_by_rules(found["value"]).date:
            self.answer("date", found["value"])
        else:
            self._sentence(clause)

    def _set(self, name: str, value: str) -> None:
        if name == "times":
            read = read_by_rules(value)
            if read.start_time and read.end_time:
                self.changes.update(start_time=read.start_time, end_time=read.end_time, ends_next_day=False)
            else:
                self.again("start_time", "end_time")
        elif name == "session_choice":
            if counted := _A_NUMBER.fullmatch(value.strip().rstrip(".!")):
                self._count(session_count_in(f"{counted['number']} sessions") or 1)
            else:
                self.answer("session_choice", value)
        else:
            self.answer(name, value)

    def _count(self, count: int) -> None:
        self.changes.update(CLEARS["session_choice"])
        self.changes.update({"session_choice": "SINGLE"} if count == 1 else {"session_choice": "MULTIPLE", "session_count": count})

    def _sentence(self, clause: str) -> None:
        """Details a plain sentence states ("in Mumbai", "hosted by Anand", "3 sessions")."""
        read = read_by_rules(clause).model_dump(exclude_unset=True)
        found = {name: read[name] for name in _FROM_A_SENTENCE if read.get(name) not in (None, [])}
        if "session_count" in found and not found.get("sessions"):
            self._count(found.pop("session_count"))
            found.pop("session_choice", None)
        elif found.get("session_choice") == "SINGLE":
            self.changes.update(CLEARS["session_choice"])
        if found.get("rsvp") is False:
            found["rsvp_last_date"] = None
        if found.get("food") is False:
            found["food_options"] = []
        if found.get("description_choice") == "NONE":
            found["description"] = None
        if not found:
            self.not_understood.append(clause)
        self.changes.update(found)


def read_change(text: str, current: dict[str, Any], today: date) -> PlanPatch:
    """The patch a request for changes asks for."""
    reading = _Reading(current, today)
    rest = (text or "").strip()
    # a list of sessions has its own separators, so it is taken whole
    if listed := _SESSION_LIST.search(rest):
        reading.answer("sessions", listed["value"])
        rest = rest[: listed.start()].rstrip(" ,.;")
        rest = re.sub(r"(?:\band\b|\balso\b)$", "", rest).strip()
    for clause in _SPLIT.split(rest):
        reading.clause(clause or "")
    return PlanPatch(changes=reading.changes, reopen=reading.reopen, candidates=reading.candidates, not_understood=reading.not_understood)


def apply_patch(requirements: dict[str, Any], patch: PlanPatch) -> dict[str, Any]:
    """The requirements with the patch applied: new values set, reopened details cleared."""
    updated = {**requirements, **patch.changes}
    for name in patch.reopen:
        updated.update(CLEARS[name])
    return updated
