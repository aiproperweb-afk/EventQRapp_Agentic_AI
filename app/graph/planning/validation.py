"""Every rule an event's details must meet before a plan can go on to approval. No model is involved.

The conversation uses these to ask again, with the reason; planning checks the same rules once more on the final details and hands
anything wrong back to the conversation. Limits follow the backend's validators (`event.validator.ts`, `session.validator.ts`) and the
rules of Add Event.

The one backend rule not checked here is the shorter title a particular card design may allow: the assistant chooses no card, and the
standard card the platform then uses has no limit of its own.
"""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from app.schemas.plan import (
    DESCRIPTION_MAX_LENGTH,
    FOOD_OPTION_MAX_LENGTH,
    LOCATION_MAX_LENGTH,
    MAX_FOOD_OPTIONS,
    MAX_SESSIONS,
    NAME_MAX_LENGTH,
    SESSION_DESCRIPTION_MAX_LENGTH,
    TITLE_MAX_LENGTH,
    TITLE_MIN_LENGTH,
    event_window,
    read_clock,
    session_window,
)
from app.schemas.requirements import EventRequirements
from app.services.platform import Platform
from app.utils.dates import resolve_dates
from app.utils.phone import is_valid_phone

# a rule of the assistant, not of the platform: the number is only used to estimate the cost
MAX_EXPECTED_GUESTS = 1_000_000
# sessions are suggested only for a short list, and only when each gets a useful stretch of the event
MAX_SUGGESTED_SESSIONS = 12
MIN_SUGGESTED_MINUTES = 15
_ROUND_TO_MINUTES = 5
STILL_NEEDED = "This is still needed."


def stored_length(text: str) -> int:
    """The length as the backend's database counts it: emoji and other symbols outside the basic plane count as two.

    Only the host name and session names are limited there; the other limits are the request validators', which count characters.
    """
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def _too_long(text: object, limit: int, what: str, length: Callable[[str], int] = len) -> str:
    value = str(text or "").strip()
    if length(value) <= limit:
        return ""
    counted = " (emoji and some symbols count as two)" if len(value) <= limit else ""
    return f"{what} can be at most {limit} characters{counted}."


def requirement_problems(requirements: dict[str, Any], now: datetime, rsvp_offered: bool = True, food_offered: bool = True) -> dict[str, str]:
    """Values the user gave that no plan can use, by detail, each with the reason."""
    problems: dict[str, str] = {}
    title = str(requirements.get("title") or "").strip()
    if title and not TITLE_MIN_LENGTH <= len(title) <= TITLE_MAX_LENGTH:
        problems["title"] = f"The event name needs {TITLE_MIN_LENGTH} to {TITLE_MAX_LENGTH} characters."
    for name, limit, what, length in (
        ("location", LOCATION_MAX_LENGTH, "The location", len),
        ("host_name", NAME_MAX_LENGTH, "The host name", stored_length),
        ("description", DESCRIPTION_MAX_LENGTH, "The description", len),
    ):
        if reason := _too_long(requirements.get(name), limit, what, length):
            problems[name] = reason
    contact = requirements.get("contact_number")
    if contact and not is_valid_phone(str(contact)):
        problems["contact_number"] = "The contact number needs 10 digits."
    guests = requirements.get("expected_guests")
    if guests and guests > MAX_EXPECTED_GUESTS:
        problems["expected_guests"] = f"Give a number of guests up to {MAX_EXPECTED_GUESTS:,}, or skip it."

    print_only = requirements.get("invitation_type") == "PRINT"
    if food_offered and not print_only and requirements.get("food"):
        options = [str(option) for option in requirements.get("food_options") or []]
        if len(options) > MAX_FOOD_OPTIONS:
            problems["food_options"] = f"List at most {MAX_FOOD_OPTIONS} food choices."
        elif any(len(option) > FOOD_OPTION_MAX_LENGTH for option in options):
            problems["food_options"] = f"Each food choice can be at most {FOOD_OPTION_MAX_LENGTH} characters."

    problems.update(_schedule_problems(requirements, now))
    if not rsvp_offered or print_only:
        problems.pop("rsvp_last_date", None)  # nobody is asked to respond, so the date does not matter
    return problems


def _schedule_problems(requirements: dict[str, Any], now: datetime) -> dict[str, str]:
    problems: dict[str, str] = {}
    for name in ("start_time", "end_time"):
        value = requirements.get(name)
        if value and read_clock(value) is None:
            problems[name] = f"I could not read '{value}' as a time. Write it like 6:00 PM or 18:00."
    phrase = requirements.get("date")
    if not phrase:
        return problems
    dates = resolve_dates(str(phrase), now.date())
    if dates is None:
        return {**problems, "date": f"I could not read '{phrase}' as a date."}
    if dates.start < now.date():
        return {**problems, "date": f"'{phrase}' has already passed."}
    start_time = read_clock(requirements.get("start_time"))
    if start_time and datetime.combine(dates.start, start_time, tzinfo=now.tzinfo) <= now:
        problems["start_time"] = f"{requirements['start_time']} on that day has already passed."

    window = event_window(requirements, now.date(), now.tzinfo)
    if window and window[1] <= window[0]:
        problems["end_time"] = "The end must be after the start. If it ends the next day, write for example \"1am next day\"."

    last = requirements.get("rsvp_last_date")
    if last and requirements.get("rsvp"):
        answered = resolve_dates(str(last), now.date())
        ends = window[1].date() if window else dates.end
        if answered is None:
            problems["rsvp_last_date"] = f"I could not read '{last}' as a date."
        elif not now.date() <= answered.start <= ends:
            problems["rsvp_last_date"] = "The last date to respond must be between today and the end of the event."

    if requirements.get("session_choice") == "MULTIPLE":
        # the sessions are checked against the event only once its own times make sense
        usable = window if window and window[1] > window[0] else None
        if reason := _session_problem(requirements.get("sessions") or [], usable, dates.end > dates.start, now.date()):
            problems["sessions"] = reason
        elif usable and (reason := _order_problem(requirements, usable[0], now.date())):
            problems["session_order"] = reason
    return problems


def _session_problem(sessions: list[dict[str, Any]], window: tuple[datetime, datetime] | None, several_days: bool, today: date) -> str:
    """What is wrong with the session list, or "" when every session can be created."""
    if len(sessions) > MAX_SESSIONS:
        return f"List at most {MAX_SESSIONS} sessions."
    names: set[str] = set()
    for session in sessions:
        name = str(session.get("name") or "").strip()
        if not name:
            return "Each session needs a name."
        if stored_length(name) > NAME_MAX_LENGTH:
            counted = " (emoji and some symbols count as two)" if len(name) <= NAME_MAX_LENGTH else ""
            return f"A session name can be at most {NAME_MAX_LENGTH} characters{counted}: '{name[:40]}…' is longer."
        if name.casefold() in names:
            return f"Each session needs its own name: '{name}' appears twice."
        names.add(name.casefold())
        if reason := _too_long(session.get("description"), SESSION_DESCRIPTION_MAX_LENGTH, f"The description of session '{name}'"):
            return reason
        start, end = session.get("start_time"), session.get("end_time")
        if any(value and read_clock(value) is None for value in (start, end)):
            return f"I could not read the times of session '{name}'."
        if not (window and start and end):
            continue
        times = session_window(session, window[0], today)
        if times is None:
            return f"I could not read the date of session '{name}'."
        if several_days and not session.get("date"):
            return f"The event has several days: give the date of session '{name}'."
        if times[1] <= times[0]:
            return f"Session '{name}' must end after it starts."
        if times[0] < window[0] or times[1] > window[1]:
            return f"Session '{name}' is outside the event's start and end."
    return ""


def _order_problem(requirements: dict[str, Any], event_start: datetime, today: date) -> str:
    """The platform makes the first session created the entry session: a list that does not start with the earliest one is confirmed."""
    sessions = requirements.get("sessions") or []
    if len(sessions) < 2 or requirements.get("session_order_confirmed"):
        return ""
    wanted = requirements.get("session_count")
    if wanted and wanted != len(sessions):
        return ""  # the list is still incomplete
    times = [session_window(session, event_start, today) for session in sessions]
    if any(t is None for t in times):
        return ""
    earliest = min(range(len(sessions)), key=lambda i: times[i][0])
    if times[0][0] <= times[earliest][0]:
        return ""
    return (
        f"The first session you listed, '{sessions[0]['name']}', becomes the entry session, "
        f"but '{sessions[earliest]['name']}' starts before it."
    )


def in_time_order(requirements: dict[str, Any], today: date) -> list[dict[str, Any]]:
    """The sessions, earliest first (those that start together keep the order they were listed in)."""
    sessions = list(requirements.get("sessions") or [])
    window = event_window(requirements, today, None)
    if not window:
        return sessions
    return sorted(sessions, key=lambda s: (session_window(s, window[0], today) or (datetime.max, datetime.max))[0])


def session_slots(requirements: dict[str, Any], today: date) -> list[dict[str, str | None]] | None:
    """The times suggested sessions would get: the event shared out evenly, in order. None when that cannot be done."""
    count = requirements.get("session_count")
    window = event_window(requirements, today, None)
    if not count or not 1 <= count <= MAX_SUGGESTED_SESSIONS or not window or window[1] <= window[0]:
        return None
    start, end = window
    days = resolve_dates(str(requirements.get("date")), today)
    assert days is not None  # event_window has read the same date
    several = days.end > days.start
    if several:
        # each day runs from the start time to the end time; the sessions are spread over the days in turn
        first_start, daily_end = start.time(), end.time()
        if requirements.get("ends_next_day") or daily_end <= first_start:
            return None
        total = (days.end - days.start).days + 1
        used = min(total, count)
        spans = []
        for index in range(used):
            day = days.start + timedelta(days=index)
            here = count // used + (1 if index < count % used else 0)
            spans.append((datetime.combine(day, first_start), datetime.combine(day, daily_end), here))
    else:
        spans = [(start, end, count)]

    slots: list[dict[str, str | None]] = []
    for begins, finishes, here in spans:
        length = int((finishes - begins).total_seconds() // 60) // here
        length -= length % _ROUND_TO_MINUTES
        if length < MIN_SUGGESTED_MINUTES:
            return None
        for index in range(here):
            opens = begins + timedelta(minutes=length * index)
            closes = finishes if index == here - 1 else opens + timedelta(minutes=length)
            # a session is written as one day with two times, so it cannot cross midnight
            if closes.date() != opens.date() or closes.time() == time(0):
                return None
            written = opens.date().isoformat() if several or opens.date() != start.date() else None
            slots.append({"date": written, "start_time": f"{opens:%H:%M}", "end_time": f"{closes:%H:%M}"})
    return slots


def suggested_sessions(requirements: dict[str, Any], today: date) -> list[dict[str, Any]] | None:
    """The suggested names with their times, when the whole suggestion still passes every session rule."""
    names = requirements.get("suggested_session_names") or []
    slots = session_slots(requirements, today)
    if not slots or len(names) != len(slots):
        return None
    sessions = [{"name": name, "description": None, **slot} for name, slot in zip(names, slots, strict=True)]
    window = event_window(requirements, today, None)
    assert window is not None
    several = (window[1].date() - window[0].date()).days > 0 and not requirements.get("ends_next_day")
    return None if _session_problem(sessions, window, several, today) else sessions


def platform_rule_problems(requirements: dict[str, Any], platform: Platform) -> dict[str, str]:
    """What the platform would no longer accept: the type, its kind, or (for an administrator) the organizer."""
    problems: dict[str, str] = {}
    categories = platform.categories()
    # without the list nothing can be checked: the plan then says the category is not matched
    if categories and requirements.get("category"):
        chosen = next((c for c in categories if c.id == requirements.get("category_id")), None)
        if chosen is None:
            problems["category"] = f"'{requirements['category']}' is not an active type on the platform. Choose one from the list."
        elif chosen.subcategories and requirements.get("subcategory_id") not in {s.id for s in chosen.subcategories}:
            problems["subcategory"] = f"Choose an active kind of {chosen.name}."
        elif requirements.get("subcategory_id") and not chosen.subcategories:
            problems["category"] = f"'{chosen.name}' no longer has that kind. Choose the type again."
    if platform.user and platform.user.role == "ADMIN":
        organizer_id = requirements.get("organizer_id")
        if not organizer_id or platform.organizer(organizer_id) is None:
            problems["organizer"] = "That organizer is not available. Name an active organizer."
    return problems


def check_requirements(requirements: dict[str, Any], platform: Platform, now: datetime) -> dict[str, str]:
    """Everything that stops a plan, by detail: still missing, unusable, or refused by the platform."""
    features = platform.features()
    req = EventRequirements.model_validate(requirements or {})
    problems = {name: STILL_NEEDED for name in req.get_missing_fields(features.rsvp, features.food_preference)}
    problems.update(requirement_problems(requirements, now, features.rsvp, features.food_preference))
    problems.update(platform_rule_problems(requirements, platform))
    return problems
