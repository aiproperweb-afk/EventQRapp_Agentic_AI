"""Reads what the user has already told us, and keeps it honest: nothing is taken as given unless the user plainly said it.

The rules below take a detail only when the wording is clear ("called X", "in Pune", "hosted by Y"). What is merely likely, such as a
reading by the model or a time that could be morning or evening, becomes a *candidate*: it is offered as an option in a question and
counts only once the user picks it. A language model fills gaps with plausible inventions, so nothing it returns is trusted until it
is found in what the user wrote.
"""

import re
from datetime import date
from typing import Any

from app.schemas.plan import MAX_SESSIONS
from app.schemas.requirements import EventRequirements, SessionRequirement
from app.utils.dates import (
    clock_label,
    date_choices,
    find_date_phrase,
    find_time_phrase,
    read_times,
)
from app.utils.phone import find_phone, normalise_phone

EVENT_NOUNS = (
    "conference", "meetup", "hackathon", "workshop", "webinar", "concert", "summit", "seminar", "party", "festival",
    "exhibition", "wedding", "reception", "gala", "launch", "awards", "expo", "fair", "celebration", "ceremony", "convocation", "reunion",
    "anniversary", "birthday", "engagement", "marathon", "tournament", "fest", "competition", "meet", "mixer",
)
_FILLER = {
    "a", "an", "the", "of", "in", "at", "on", "for", "and", "to", "with", "my", "our", "new", "event", "events",
    "create", "host", "organize", "organise", "plan", "start", "setup", "set", "up", "please", "i", "want", "we",
}
_NOT_PLACES = {
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
    "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "monday",
    "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "the", "noon",
}
_NON_ANSWER = re.compile(
    r"^\s*(?:no|none|nothing|skip|later|not sure|unsure|no idea|i\s+(?:do\s*n[o']t|dont)\s+know|still\s+no.*|don'?t\s+know|\?+)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_NUMBER_WORDS = {w: n for n, w in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), start=1)}
_SESSION_COUNT = re.compile(r"\b(\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")\s+(?:\w+\s+)?sessions?\b", re.IGNORECASE)
_UNIT_NOT_PEOPLE = r"(?!\s*(?:days?|hours?|hrs?|minutes?|mins?|weeks?|months?|sessions?|tracks?|speakers?|rupees|rs\b|inr))"
_PRICE_TALK = re.compile(
    r"₹|\$\s*\d|\brs\.?\s*\d|\d\s*(?:rupees?|rs\b|inr\b)|\bentry fee\b|\bfree entry\b|\bfree\s+tickets?\b"
    r"|\bticket(?:s|ing)?\b[^.;]{0,40}(?:\bpric\w*|\bcosts?\b|\bfee\b|\bfree\b|\d)|\bpric\w*[^.;]{0,20}\bticket",
    re.IGNORECASE,
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def _numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def _said(value: str, text: str) -> bool:
    """Every meaningful word of `value` was written by the user."""
    meaningful = [w for w in _words(value) if w not in _FILLER]
    said = set(_words(text))
    return bool(meaningful) and all(w in said for w in meaningful)


_RSVP_BY = re.compile(
    r"\b(?:rsvp|last date to (?:respond|reply|accept|rsvp)|respond|reply|responses?|replies)\b"
    r"[^.;,\n]{0,30}?\b(?:by|before|until|till|closes?(?:\s+on)?|last date(?:\s+is)?|is)\b\s*:?\s*",
    re.IGNORECASE,
)


def _split_rsvp_date(text: str) -> tuple[str, str | None]:
    """(the text without its "RSVP by <date>" part, that date's wording). The event's date is read from what is left."""
    for cue in _RSVP_BY.finditer(text or ""):
        after = text[cue.end() :]
        phrase = find_date_phrase(after[:60])
        if phrase and after.lstrip().startswith(phrase):
            end = text.index(phrase, cue.end()) + len(phrase)
            return f"{text[: cue.start()]} {text[end:]}", phrase
    return text, None


def _without_when(text: str) -> str:
    phone = find_phone(text)
    times = re.findall(r"\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?|\d{1,2}:\d{2}", text, re.IGNORECASE)
    for phrase in (find_date_phrase(text), *times, phone[0] if phone else None):
        if phrase:
            text = text.replace(phrase, " ")
    return _SESSION_COUNT.sub(" ", text)


def _is_generic_title(title: str) -> bool:
    return all(w in _FILLER or w in EVENT_NOUNS for w in _words(title))


def session_count_in(text: str) -> int | None:
    match = _SESSION_COUNT.search(text or "")
    if not match:
        return None
    token = match[1].lower()
    value = _NUMBER_WORDS.get(token) or int(token)
    return value if value > 0 else None


def _category_in(text: str) -> str | None:
    for noun in EVENT_NOUNS:
        if re.search(rf"\b{noun}\b", text, re.IGNORECASE):
            return noun.capitalize()
    return None


def _guests_in(text: str) -> int | None:
    cleaned = _without_when(text)
    match = (
        re.search(r"(\d[\d,]*)\s*\+?\s*(?:people|persons|attendees|participants|guests|invitees|seats|pax)\b", cleaned, re.IGNORECASE)
        or re.search(r"\b(?:capacity|audience|attendance)(?:\s+(?:of|is|:))?\s*:?\s*(\d[\d,]*)", cleaned, re.IGNORECASE)
        or re.search(rf"\b(?:for|invite|inviting|expecting|expected(?:\s+to\s+have)?)\s+(?:about\s+|around\s+)?(\d[\d,]*)\b{_UNIT_NOT_PEOPLE}", cleaned, re.IGNORECASE)
    )
    value = int(match[1].replace(",", "")) if match else 0
    return value or None


def _host_in(text: str) -> str | None:
    match = re.search(
        r"\b(?:(?:hosted|organi[sz]ed)\s+by|host(?:\s+name)?\s*(?:is\b|:))\s*([\w&.' -]+?)"
        r"(?=\s*(?:[,;]|\.(?:\s|$)|$|\s+(?:on|at|in|for|from|with|and\s+(?:contact|phone)|contact|phone|call|mobile)\b))",
        text, re.IGNORECASE,
    )
    if match:
        return match[1].strip()
    # "Host Mira Das, contact 9831098310": the word starts a sentence and a capitalised name follows it (not "Host a wedding")
    labelled = re.search(r"(?:^|[.;]\s+)[Hh]ost\s+([A-Z][\w&'-]*\.?(?:\s+[A-Z][\w&'-]*\.?){0,4})(?=\s*[,;]|\s*\.(?:\s|$))", text)
    return labelled[1].strip() if labelled else None


def _invitation_type_in(text: str) -> str | None:
    lower = text.lower()
    if re.search(r"\bprint(?:ed)?\s*(?:and|&|\+)\s*digital\b|\bdigital\s*(?:and|&|\+)\s*print(?:ed)?\b|\bboth\s+(?:print|digital)", lower):
        return "BOTH"
    if re.search(r"\bprint(?:ed)?[\s-]*only\b|\bonly\s+print(?:ed)?\b|\bprinted\s+(?:cards|invitations|invites)\b", lower):
        return "PRINT"
    if re.search(r"\bdigital\s+(?:only|cards|invitations|invites)\b|\bonly\s+digital\b|\b(?:invitations?|invites?)\s+(?:will\s+be\s+|are\s+)?digital(?:ly)?\b", lower):
        return "DIGITAL"
    return None


def _rsvp_in(text: str) -> bool | None:
    if re.search(r"\b(?:no|without|disable|skip)\s+(?:an?\s+)?rsvp\b|\brsvp\s+(?:is\s+)?(?:off|disabled|not\s+(?:needed|required))\b", text, re.IGNORECASE):
        return False
    wanted = r"\b(?:with|enable|need|want|add|collect|ask for|turn on)\s+(?:an?\s+|the\s+)?rsvps?\b|\brsvp\s+(?:is\s+)?(?:on|enabled|needed|required|yes)\b|\brsvp\s*:\s*yes\b"
    return True if re.search(wanted, text, re.IGNORECASE) or _split_rsvp_date(text)[1] else None


def split_options(text: str) -> list[str]:
    """A written list ("veg, non-veg and jain") as separate choices."""
    parts = [part.strip(" .'\"") for part in re.split(r"\s*(?:,|;|/|\band\b|\bor\b)\s*", text or "", flags=re.IGNORECASE)]
    return list(dict.fromkeys(part for part in parts if part))


def _food_in(text: str) -> tuple[bool | None, list[str]]:
    """Whether a food preference is to be asked, and the choices if they were listed."""
    if re.search(r"\b(?:no|without|skip)\s+(?:food|meal|dietary)(?:\s+(?:preference|choice|option)s?)?\b", text, re.IGNORECASE):
        return False, []
    listed = re.search(r"\bfood\s+(?:options?|choices?|preferences?)\s*(?::|are\b|is\b)\s*([^.;\n]+)", text, re.IGNORECASE)
    written = re.split(r"\b(?:description|hosted by|contact|phone|rsvp|sessions?\s*:)", listed[1], maxsplit=1, flags=re.IGNORECASE)[0] if listed else ""
    options = split_options(written)
    if options or re.search(r"\b(?:ask|collect|with|need|want|add)\b[^.;,]{0,20}\b(?:food|meal|dietary)\s+(?:preference|choice)s?\b", text, re.IGNORECASE):
        return True, options
    return None, []


def _session_choice_in(text: str) -> str | None:
    if re.search(r"\b(?:single|one|only one|just one)\s+session\b|\bno\s+(?:separate\s+)?sessions\b", text, re.IGNORECASE):
        return "SINGLE"
    count = session_count_in(text)
    if (count and count > 1) or re.search(r"\b(?:multiple|several|many)\s+sessions\b", text, re.IGNORECASE):
        return "MULTIPLE"
    return None


def parse_sessions(text: str) -> tuple[list[SessionRequirement], str | None]:
    """Sessions written as "Name 10am-11am; Other 11:00-13:00" (each may carry a date). (sessions, what is wrong)."""
    sessions: list[SessionRequirement] = []
    for part in re.split(r"[;\n]|,(?=\s*[A-Za-z])", text or ""):
        part = part.strip(" .")
        if not part:
            continue
        day = find_date_phrase(part)
        rest = part.replace(day, " ") if day else part
        times = read_times(rest)
        name = re.split(r"(?=\b\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m|-|–|to\b)|\b\d{1,2}:\d{2}|\bnoon\b)", rest, maxsplit=1, flags=re.IGNORECASE)[0]
        name = re.sub(r"\b(?:from|at|on)\s*$", "", name.strip(), flags=re.IGNORECASE).strip(" :-–,")
        if times.unclear:
            return [], f"In '{part}', say am or pm for each time."
        if not name or times.start is None or times.end is None:
            return [], f"I need a name, a start time and an end time for each session: '{part}' is incomplete."
        sessions.append(SessionRequirement(name=name, date=day, start_time=f"{times.start:%H:%M}", end_time=f"{times.end:%H:%M}"))
    if not sessions:
        return [], "List each session with its time."
    if len(sessions) > MAX_SESSIONS:
        return [], f"List at most {MAX_SESSIONS} sessions."
    if len({s.name.casefold() for s in sessions}) != len(sessions):
        return [], "Each session needs its own name."
    return sessions, None


_ABOUT_THE_EVENT = re.compile(r"\b(?:event|it|actually|starts?|ends?|runs?|change|make)\b", re.IGNORECASE)


def read_session_reply(text: str, asked: list[str], found: EventRequirements) -> EventRequirements:
    """A typed list of sessions, given while it is asked for: its times are the sessions', never the event's."""
    if not {"sessions", "sessions_confirm"} & set(asked):
        return found
    sessions, problem = parse_sessions(text)
    if problem or any(_ABOUT_THE_EVENT.search(s.name) for s in sessions):
        if ";" not in text:
            return found
        sessions = []
    data = {k: v for k, v in found.model_dump(exclude_unset=True).items() if k not in ("date", "start_time", "end_time", "ends_next_day")}
    if sessions:
        data.update(session_choice="MULTIPLE", sessions=[s.model_dump() for s in sessions], session_count=len(sessions))
    return EventRequirements.model_validate(data)


_SESSION_LIST = re.compile(r"\bsessions?\s*:\s*.+?(?=\.(?:\s|$)|\b(?:hosted by|contact|phone|description)\b|$)", re.IGNORECASE | re.DOTALL)


def _sessions_in(text: str) -> list[SessionRequirement]:
    """Sessions the user listed after "Sessions:", each with its times."""
    listed = re.search(r"\bsessions?\s*:\s*(.+)", text, re.IGNORECASE | re.DOTALL)
    if not listed:
        return []
    part = re.split(r"\.(?:\s|$)|\b(?:hosted by|contact|phone|description)\b", listed[1], maxsplit=1, flags=re.IGNORECASE)[0]
    return parse_sessions(part)[0]


def _organizer_in(text: str) -> str | None:
    """An administrator naming whose event it is ("for organizer Acme", "organizer: asha@example.com")."""
    match = re.search(
        r"\b(?:for\s+(?:the\s+)?organi[sz]er|organi[sz]er(?:\s+(?:name|account))?\s*(?:is\b|:))\s*([\w&.@+' -]+?)"
        r"(?=\s*(?:[,;]|\.(?:\s|$)|$|\s+(?:on|at|in|for|from|with|hosted|contact|phone)\b))",
        text, re.IGNORECASE,
    )
    return match[1].strip() if match else None


_STOP = r"(?=\s+(?:in|on|for|at|with|from|hosted|organi[sz]ed)\b|\s*[,.;!?]|$)"
_CALLED = re.compile(rf"\b(?:called|named|titled|call it|name it|(?:title|event name)(?:\s+is|\s*:))\s*[\"']?([\w &'-]+?)[\"']?{_STOP}", re.IGNORECASE)
_MADE = re.compile(rf"\b(?:create|host(?!\s+(?:is|name)\b)|organi[sz]e|plan)\s+(?:(?:a|an|the|new)\b\s*)*([\w &'-]+?){_STOP}", re.IGNORECASE)


def _is_proper_name(words: str) -> bool:
    """Written as a name: two or more words that carry meaning, each starting with a capital or a number."""
    meaningful = [w for w in re.findall(r"[\w'-]+", words) if w.lower() not in _FILLER]
    return len(meaningful) > 1 and all(w[0].isupper() or w[0].isdigit() for w in meaningful)


def title_in(text: str) -> tuple[str | None, bool]:
    """(a title, whether the user plainly gave it as the name)."""
    called = _CALLED.search(text)
    if called:
        return called[1].strip(), True
    # a date or a time ends a name ("plan a conference next Friday")
    for phrase in (find_date_phrase(text), find_time_phrase(text)):
        if phrase:
            text = text.replace(phrase, ",")
    made = _MADE.search(text)
    if made and len(made[1].strip()) > 2 and not _is_generic_title(made[1]):
        words = made[1].strip()
        return words, _is_proper_name(words)
    return None, False


def location_in(text: str) -> str | None:
    stated = re.search(r"\b(?:venue|city|location)\s*(?::|is\b)\s*([\w&.' -]+?)(?=\s*(?:[,;]|\.(?:\s|$)|$|\s+(?:on|at|from|with|hosted|contact|phone)\b))", text, re.IGNORECASE)
    if stated:
        return stated[1].strip()
    for match in re.finditer(r"\b(?:in|at)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)(?P<more>(?:,\s*[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)?)(?=\s+(?:on|from|for|with|between)\b|\s*[.;,]|\s*$)", text):
        candidate_words = match[1].strip()
        if candidate_words.split()[0].lower() not in _NOT_PLACES:
            # "Hotel Taj, Kolkata on 14 February": the place goes on after the comma when what follows is where the sentence moves on
            return candidate_words + (match["more"] if match["more"] else "")
    for match in re.finditer(r"\b(?:in|at)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)", text):
        candidate_words = match[1].strip()
        if candidate_words.split()[0].lower() not in _NOT_PLACES:
            return candidate_words
    return None


def without_title(text: str) -> str:
    """The text without a name given as "called X", so that the words of a name are not read as other details."""
    called = _CALLED.search(text)
    return f"{text[: called.start()]} {text[called.end() :]}" if called else text


def read_by_rules(text: str) -> EventRequirements:
    """The details the user plainly stated. Anything that could be read two ways is left out (see `candidates_from`)."""
    phone = find_phone(text)
    rest, rsvp_phrase = _split_rsvp_date(text)
    title, certain_title = title_in(text)
    # the times of listed sessions are not the event's
    times = read_times(_SESSION_LIST.sub(" ", rest))
    date_phrase = find_date_phrase(rest)
    food, food_options = _food_in(text)
    sessions = _sessions_in(text)
    described = re.search(r"\bdescription\s*(?::|is\b)\s*[\"']?(.+?)[\"']?(?=\s*(?:\.(?:\s|$)|;|\n|$))", text, re.IGNORECASE)
    no_description = re.search(r"\b(?:no|without|skip)\s+(?:a\s+)?description\b", text, re.IGNORECASE)
    unclear_date = bool(date_phrase) and date_choices(date_phrase, date.today()) is not None
    unclear_rsvp = bool(rsvp_phrase) and date_choices(rsvp_phrase, date.today()) is not None
    data: dict[str, object] = {
        # an event's name may contain a type word ("Soil Summit"): the type is read from the rest when the name is given apart
        "category": _category_in(without_title(text)),
        "title": title if certain_title else None,
        "expected_guests": _guests_in(rest),
        "date": None if unclear_date else date_phrase,
        "start_time": f"{times.start:%H:%M}" if times.start else None,
        "end_time": f"{times.end:%H:%M}" if times.end else None,
        "session_count": session_count_in(text),
        "session_choice": "MULTIPLE" if len(sessions) > 1 else _session_choice_in(text),
        "sessions": sessions,
        "location": location_in(without_title(text)),
        "host_name": _host_in(text),
        "organizer_name": _organizer_in(text),
        "contact_number": phone[1] if phone else None,
        "invitation_type": _invitation_type_in(text),
        "rsvp": _rsvp_in(text),
        "rsvp_last_date": None if unclear_rsvp else rsvp_phrase,
        "food": food,
        "food_options": food_options,
        "description": described[1].strip() if described else None,
        "description_choice": "TEXT" if described else ("NONE" if no_description else None),
        "ticket_price_mentioned": bool(_PRICE_TALK.search(text)),
    }
    return EventRequirements.model_validate({k: v for k, v in data.items() if v not in (None, [])})


def candidate(note: str, *options: tuple[str, str]) -> dict[str, Any]:
    """Something to confirm: why it is asked, and the readings offered as (value, label)."""
    return {"note": note, "options": [{"value": value, "label": label} for value, label in options]}


def candidates_from(model: EventRequirements, text: str, today: date) -> dict[str, dict[str, Any]]:
    """What the message suggests but does not plainly say, by detail. The user is asked to confirm each."""
    found: dict[str, dict[str, Any]] = {}
    rest, rsvp_phrase = _split_rsvp_date(text)
    title, certain_title = title_in(text)
    guessed = title if title and not certain_title else model.title
    if guessed:
        found["title"] = candidate("", (guessed, guessed))
    for name, value in (("location", model.location), ("host_name", model.host_name)):
        if value:
            found[name] = candidate("Please confirm this from your message.", (value, value))
    if model.expected_guests:
        found["expected_guests"] = candidate("Please confirm this from your message.", (str(model.expected_guests), str(model.expected_guests)))
    if model.description:
        found["description"] = candidate("Should this be the description?", (model.description[:180], model.description[:180]))
    if model.sessions:
        found["sessions"] = candidate(f"Your message mentions: {', '.join(s.name for s in model.sessions)}.")
    for name, phrase in (("date", find_date_phrase(rest)), ("rsvp_last_date", rsvp_phrase)):
        choices = date_choices(phrase, today) if phrase else None
        if choices:
            found[name] = candidate(f"You wrote '{phrase}'. Which date exactly?", *choices)
    for key, halves in read_times(rest).unclear.items():
        options = [(f"{value:%H:%M}", clock_label(value)) for value in halves]
        found[f"{key}_time"] = candidate("Is that in the morning or the evening?", *options)
    return found


def ground(extracted: EventRequirements, text: str) -> EventRequirements:
    """The parts of a model's extraction that the user's words support.

    Dates, times, choices and any talk of prices are never taken from a model: the rules read those from the user's words.
    """
    kept: dict[str, object] = {}
    # whose account the event belongs to is not who hosts it, nor part of its name or place
    organizer = _organizer_in(text)
    rest = text.replace(organizer, " ") if organizer else text
    # a host the user introduced ("hosted by ...") wins over the model's choice of name
    host = _host_in(text)
    if host:
        kept["host_name"] = host
    elif extracted.host_name and _said(extracted.host_name, rest):
        kept["host_name"] = extracted.host_name
    number = normalise_phone(extracted.contact_number or "")
    if len(number) == 10 and number in re.sub(r"\D", "", text):
        kept["contact_number"] = number
    if extracted.title and _said(extracted.title, rest) and not _is_generic_title(extracted.title):
        kept["title"] = extracted.title
    if extracted.category and re.search(rf"\b{re.escape(extracted.category)}\b", text, re.IGNORECASE):
        kept["category"] = extracted.category
    if extracted.location:
        parts = [p.strip() for p in extracted.location.split(",")]
        supported: list[str] = []
        for part in parts:  # "Delhi, India" when only "Delhi" was written keeps "Delhi"
            if not (_said(part, rest) and part.split()[0].lower() not in _NOT_PLACES):
                break
            supported.append(part)
        if supported:
            kept["location"] = ", ".join(supported)
    if extracted.expected_guests and float(extracted.expected_guests) in _numbers(_without_when(text)):
        kept["expected_guests"] = extracted.expected_guests
    if extracted.description and extracted.description.strip().lower() in text.lower():
        kept["description"] = extracted.description.strip()

    kept["sessions"] = [
        SessionRequirement(name=s.name)
        for s in extracted.sessions
        if _said(s.name, text) and not re.fullmatch(r"\s*sessions?\s*\d*\s*", s.name, re.IGNORECASE)
    ]
    return EventRequirements.model_validate({k: v for k, v in kept.items() if v not in (None, [])})


def fill_gaps(first: EventRequirements, second: EventRequirements) -> EventRequirements:
    """`first`, with anything it lacks taken from `second`."""
    data = first.model_dump(exclude_unset=True)
    for key, value in second.model_dump(exclude_unset=True).items():
        if data.get(key) in (None, []) and value not in (None, []):
            data[key] = value
    return EventRequirements.model_validate(data)


def read_direct_answer(text: str, asked: list[str], found: EventRequirements) -> EventRequirements:
    """A bare reply to a question the agent asked ("98765 43210", "Salt Lake Stadium") fills that field."""
    answer = text.strip().strip("\"'").rstrip(".!")
    if not asked or not answer or _NON_ANSWER.match(answer):
        return found
    if re.fullmatch(r"\+?[\d\s-]+", answer):
        if "contact_number" in asked:  # a wrong length is kept too, so that it is asked about
            return found.model_copy(update={"contact_number": normalise_phone(answer)})
        return found
    # the questions that take free text, and the requirement each answer fills
    answers = {"title": "title", "location": "location", "category": "category", "subcategory": "subcategory", "host_name": "host_name", "organizer": "organizer_name"}
    text_fields = [f for f in asked if f in answers]
    phone = find_phone(answer)
    if phone and text_fields == ["host_name"] and found.host_name is None:
        # "Priya Sharma, 98765 43210" answers both the host and the number
        rest = re.sub(r"\b(?:contact|phone|mobile|number|no|call|is|and)\b|[:,;()-]", " ", answer.replace(phone[0], " "), flags=re.IGNORECASE)
        if 0 < len(rest.split()) <= 6 and not find_date_phrase(rest):
            return found.model_copy(update={"host_name": " ".join(rest.split())})
        return found
    others = ["date", "start_time", "end_time", "expected_guests", "contact_number"]
    if "organizer" not in asked:
        others.append("organizer_name")
    nothing_else = all(getattr(found, f) is None for f in others)
    if len(asked) == 1 and len(text_fields) == 1 and nothing_else and len(answer.split()) <= 8:
        # the reply as a whole is the answer, even when a part of it also looked like something else
        return EventRequirements.model_validate({**found.model_dump(exclude_unset=True), answers[text_fields[0]]: answer})
    return found
