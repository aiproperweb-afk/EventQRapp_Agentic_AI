"""Keeps extracted requirements honest: a fact is kept only when the user's own words support it.

A language model fills gaps with plausible inventions (a date, a city, a price). Nothing it returns is trusted until it is found in
what the user wrote; anything else is dropped, so the completeness check asks for it. The rule-based reading below fills what the
model missed, and is also the fallback when the model fails.
"""

import re

from app.schemas.requirements import EventRequirements, SessionRequirement
from app.utils.dates import find_date_phrase, find_time_phrase
from app.utils.phone import find_phone, normalise_phone

EVENT_NOUNS = (
    "conference", "meetup", "hackathon", "workshop", "webinar", "concert", "summit", "seminar", "party", "festival",
    "exhibition", "wedding", "reception", "gala",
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


def _without_when(text: str) -> str:
    phone = find_phone(text)
    for phrase in (find_date_phrase(text), find_time_phrase(text), phone[0] if phone else None):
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
    return match[1].strip() if match else None


def _invitation_type_in(text: str) -> str | None:
    lower = text.lower()
    if re.search(r"\bprint(?:ed)?\s*(?:and|&|\+)\s*digital\b|\bdigital\s*(?:and|&|\+)\s*print(?:ed)?\b|\bboth\s+(?:print|digital)", lower):
        return "BOTH"
    if re.search(r"\bprint(?:ed)?[\s-]*only\b|\bonly\s+print(?:ed)?\b|\bprinted\s+(?:cards|invitations|invites)\b", lower):
        return "PRINT"
    if re.search(r"\bdigital\s+(?:only|cards|invitations|invites)\b|\bonly\s+digital\b", lower):
        return "DIGITAL"
    return None


def _rsvp_in(text: str) -> bool | None:
    if not re.search(r"\brsvp\b", text, re.IGNORECASE):
        return None
    return not re.search(r"\b(?:no|without|disable|skip)\s+(?:an?\s+)?rsvp\b|\brsvp\s+(?:off|disabled|not\s+needed)\b", text, re.IGNORECASE)


def _organizer_in(text: str) -> str | None:
    """An administrator naming whose event it is ("for organizer Acme", "organizer: asha@example.com")."""
    match = re.search(
        r"\b(?:for\s+(?:the\s+)?organi[sz]er|organi[sz]er(?:\s+(?:name|account))?\s*(?:is\b|:))\s*([\w&.@+' -]+?)"
        r"(?=\s*(?:[,;]|\.(?:\s|$)|$|\s+(?:on|at|in|for|from|with|hosted|contact|phone)\b))",
        text, re.IGNORECASE,
    )
    return match[1].strip() if match else None


def read_by_rules(text: str) -> EventRequirements:
    """Rule-based reading of the user's words (fills what the model missed; the fallback when the model fails)."""
    phone = find_phone(text)
    data: dict[str, object] = {
        "category": _category_in(text),
        "expected_guests": _guests_in(text),
        "date": find_date_phrase(text),
        "time": find_time_phrase(text),
        "session_count": session_count_in(text),
        "host_name": _host_in(text),
        "organizer_name": _organizer_in(text),
        "contact_number": phone[1] if phone else None,
        "invitation_type": _invitation_type_in(text),
        "rsvp": _rsvp_in(text),
        "ticket_price_mentioned": bool(_PRICE_TALK.search(text)),
    }
    for match in re.finditer(r"\b(?:in|at|[Vv]enue\s*:|[Cc]ity\s*:|[Ll]ocation\s*:)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*)", text):
        candidate = match[1].strip()
        if candidate.split()[0].lower() not in _NOT_PLACES:
            data["location"] = candidate
            break

    stop = r"(?:\s+(?:in|on|for|at|with|from)\b|[,.;]|$)"
    called = re.search(rf"\b(?:called|named|titled|call it|name it|title is)\s+[\"']?([\w &'-]+?)[\"']?{stop}", text, re.IGNORECASE)
    if called:
        data["title"] = called[1].strip()
    else:
        made = re.search(
            rf"\b(?:create|host(?!\s+(?:is|name)\b)|organi[sz]e|plan)\s+(?:(?:a|an|the|new)\b\s*)*([\w &'-]+?){stop}", text, re.IGNORECASE
        )
        if made and len(made[1].strip()) > 2 and not _is_generic_title(made[1]):
            data["title"] = made[1].strip()
    return EventRequirements.model_validate(data)


def ground(extracted: EventRequirements, text: str) -> EventRequirements:
    """The parts of a model's extraction that the user's words support.

    Dates, times, counts, the invitation type, RSVP and any talk of prices are always read from the user's own words by rule.
    """
    kept: dict[str, object] = {
        "date": find_date_phrase(text),
        "time": find_time_phrase(text),
        "session_count": session_count_in(text),
    }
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
        SessionRequirement(
            name=s.name,
            start_time=s.start_time if s.start_time and s.start_time.lower() in text.lower() else None,
            end_time=s.end_time if s.end_time and s.end_time.lower() in text.lower() else None,
        )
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
    nothing_else = all(getattr(found, f) is None for f in ("date", "time", "expected_guests", "contact_number"))
    if len(asked) == 1 and len(text_fields) == 1 and nothing_else and len(answer.split()) <= 8:
        # the reply as a whole is the answer, even when a part of it also looked like something else
        return found.model_copy(update={answers[text_fields[0]]: answer})
    return found
