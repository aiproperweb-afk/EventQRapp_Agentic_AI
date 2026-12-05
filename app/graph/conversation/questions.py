"""The questions to ask next: only about what is still missing, unclear or unusable, each with options to pick or a box to type in."""

from datetime import date, datetime, time, timedelta
from typing import Any

from app.core.config import get_settings
from app.graph.planning.validation import (
    in_time_order,
    requirement_problems,
    session_slots,
    suggested_sessions,
)
from app.schemas.plan import read_clock
from app.schemas.questions import Option, Question
from app.schemas.requirements import QUESTION_ORDER, EventRequirements
from app.services.platform import Platform
from app.utils.dates import clock_label, date_label, resolve_dates
from app.utils.phone import is_valid_phone, normalise_phone

# a short set that can be answered at once
MAX_QUESTIONS_PER_ROUND = 4
# these make sense only once the details they depend on are known
_WHEN = ("date", "start_time", "end_time")
_WAITS_FOR = {"card": ("category", "subcategory", "invitation_type", "title"), "rsvp_last_date": ("date",), "sessions": _WHEN, "sessions_confirm": _WHEN, "session_order": _WHEN}
_INVITATIONS = {"DIGITAL": "Digital (e-mail and WhatsApp)", "PRINT": "Printed cards", "BOTH": "Both digital and printed"}
YES_NO = (("yes", "Yes"), ("no", "No"))

Notes = dict[str, dict[str, Any]]


def pending_details(requirements: dict[str, Any], platform: Platform, platform_problems: Notes, now: datetime) -> tuple[list[str], dict[str, str]]:
    """(every detail still to be asked, in order; the reasons why a given value cannot be used)."""
    req = EventRequirements.model_validate(requirements or {})
    features = platform.features()
    problems = requirement_problems(requirements or {}, now, features.rsvp, features.food_preference)
    missing = {*req.get_missing_fields(features.rsvp, features.food_preference), *platform_problems, *problems}
    # an administrator's event belongs to an organizer: that is settled first, on its own
    if "organizer" in missing:
        return ["organizer"], problems
    return sorted(missing, key=QUESTION_ORDER.index), problems


def _clock_options(*values: time) -> list[tuple[str, str]]:
    return [(f"{value:%H:%M}", clock_label(value)) for value in values]


def _event_day(req: EventRequirements, today: date) -> date | None:
    dates = resolve_dates(req.date or "", today)
    return dates.start if dates else None


def _definition(name: str, req: EventRequirements, platform: Platform, today: date) -> tuple[str, str, str, list[tuple[str, str]]]:
    """(header, question, kind of answer, options) of one detail."""
    user = platform.user
    own = user if user and user.role != "ADMIN" else None
    if name == "organizer":
        return "Organizer", "Which organizer is this event for? Give the name or e-mail address.", "text", []
    if name == "title":
        return "Event name", "What is the event called? (3 to 50 characters)", "text", []
    if name == "category":
        options = [(c.name, c.name) for c in (platform.categories() or [])][:15]
        return "Type", "What type of event is it?", "choice" if options else "text", options
    if name == "subcategory":
        chosen = next((c for c in platform.categories() or [] if c.id == req.category_id), None)
        options = [(s.name, s.name) for s in chosen.subcategories][:15] if chosen else []
        return "Kind", f"Which kind of {req.category or 'event'} is it?", "choice" if options else "text", options
    if name == "date":
        return "Date", "On what date will it be held? (for several days, give the first and last date)", "date", []
    if name == "start_time":
        return "Start time", "What time does it start?", "time", _clock_options(time(10), time(14), time(18))
    if name == "end_time":
        if begins := read_clock(req.start_time):
            later = [time(begins.hour + hours, begins.minute) for hours in (2, 4, 8) if begins.hour + hours < 24]
        else:
            later = [time(17), time(21)]
        return "End time", "What time does it end?", "time", _clock_options(*later)
    if name == "location":
        return "Location", "In which city or venue will it be held? (up to 50 characters)", "text", []
    if name == "host_name":
        names = [own.organization_name, own.full_name] if own else [req.organizer_name]
        return "Host", "Who is hosting it? This name is shown on the invitations.", "text", [(n, n) for n in dict.fromkeys(names) if n]
    if name == "contact_number":
        number = normalise_phone(own.phone) if own else ""
        options = [(number, f"{number} (my number)")] if is_valid_phone(number) else []
        return "Contact", "Which 10-digit number can guests call?", "phone", options
    if name == "invitation_type":
        return "Invitations", "How will guests be invited?", "choice", list(_INVITATIONS.items())
    if name == "card":
        return "Card design", "Which card design should it use?", "choice", []  # the cards come from the platform match
    if name == "rsvp":
        return "RSVP", "Should guests accept or decline the invitation (RSVP)?", "choice", list(YES_NO)
    if name == "rsvp_last_date":
        options = []
        day = _event_day(req, today)
        for before, words in ((1, "The day before"), (3, "Three days before"), (0, "The day of the event")):
            if day and day - timedelta(days=before) >= today:
                last = day - timedelta(days=before)
                options.append((last.isoformat(), f"{words}: {date_label(last)}"))
        return "RSVP last date", "Until which date can guests respond?", "date", options
    if name == "food":
        return "Food preference", "Should guests be asked for their food preference?", "choice", list(YES_NO)
    if name == "food_options":
        choices = ("Vegetarian, Non-vegetarian", "Vegetarian, Non-vegetarian, Vegan")
        return "Food choices", "Which choices should guests pick from? Separate them with commas.", "text", [(c, c) for c in choices]
    if name == "session_choice":
        session = get_settings().default_session_name
        return "Sessions", "Does the event have one session or several?", "choice", [
            ("SINGLE", f"One session for the whole event ('{session}')"), ("MULTIPLE", "Several sessions"),
        ]
    if name == "sessions":
        window = ""
        if req.start_time and req.end_time:
            window = f" The event runs from {_clock_text(req.start_time)} to {_clock_text(req.end_time)}."
        days = resolve_dates(req.date or "", today)
        several = " Put each session's date in front of its time." if days and days.end > days.start else ""
        count = f" You asked for {req.session_count}." if req.session_count else ""
        # offered when the user asked for a number of sessions and named none, and there is room for them
        can_suggest = (
            not req.sessions and req.sessions_suggestion is None and bool(req.title and req.category)
            and session_slots(req.model_dump(), today) is not None
        )
        options = [("SUGGEST", "Suggest them")] if can_suggest else []
        return "Session list", f"List each session with its times, separated by ';', for example: Keynote 10am-11am; Workshop 11am-1pm.{window}{several}{count}", "text", options
    if name == "sessions_confirm":
        offered = suggested_sessions(req.model_dump(), today) or []
        listed = "; ".join(
            f"{s['name']}, {date_label(date.fromisoformat(s['date'])) + ' ' if s['date'] else ''}{_clock_text(s['start_time'])}-{_clock_text(s['end_time'])}"
            for s in offered
        )
        text = f"Suggested sessions: {listed}. Use them, or type your own list."
        return "Use these?", text, "choice", [("USE", "Use these"), ("NONE", "I will list them")]
    if name == "session_order":
        first = req.sessions[0].name if req.sessions else ""
        ordered = in_time_order(req.model_dump(), today)
        earliest = ordered[0]["name"] if ordered else ""
        return "Session order", "In which order should the sessions be created?", "choice", [
            ("TIME", f"By start time ('{earliest}' first)"), ("LISTED", f"As listed ('{first}' first)"),
        ]
    if name == "expected_guests":
        return "Guests", "About how many guests do you expect? It is used only to estimate the cost.", "number", [("SKIP", "Skip")]
    if name == "description":
        options = [("SUGGEST", "Suggest one for me")] if req.description_suggestion != "" else []
        return "Description", "How should the event be described? Type up to 180 characters, or pick an option.", "text", [*options, ("NONE", "No description")]
    return "Use this text?", f"Suggested description: \"{req.description_suggestion}\" Use it, or type your own.", "choice", [("USE", "Use this"), ("NONE", "No description")]


def build_questions(missing: list[str], requirements: dict[str, Any], platform: Platform, notes: Notes, today: date) -> list[Question]:
    """The next questions. `notes` gives, per detail, why it is asked and any readings of the user's words to offer first."""
    req = EventRequirements.model_validate(requirements or {})
    questions: list[Question] = []
    for name in missing:
        if len(questions) == MAX_QUESTIONS_PER_ROUND:
            break
        if any(needed in missing for needed in _WAITS_FOR.get(name, ())):
            continue
        header, text, kind, options = _definition(name, req, platform, today)
        note = notes.get(name) or {}
        offered = [(o["value"], o["label"]) for o in note.get("options", [])]
        # a choice offered for confirmation replaces the usual list when it answers the same thing
        if offered and name in ("start_time", "end_time", "category", "subcategory", "rsvp_last_date"):
            options = offered
        else:
            options = [*offered, *options]
        unique = dict(reversed(options))
        reason = note.get("note") or ""
        if reason.startswith("You wrote") and reason.endswith("?"):  # already the whole question
            text = ""
        questions.append(Question(
            id=name, header=header, type=kind, text=" ".join(filter(None, (reason, text))),
            options=[Option(value=value, label=unique[value]) for value in dict.fromkeys(v for v, _ in options)],
            allow_custom=name not in ("invitation_type", "card", "rsvp", "food", "session_choice", "session_order"),
            required=name != "expected_guests",
        ))
    return questions


def _clock_text(value: str) -> str:
    read = read_clock(value)
    return clock_label(read) if read else value


def summary(requirements: dict[str, Any], unusable: tuple[str, ...] | list[str] = (), today: date | None = None) -> dict[str, str]:
    """What the user has told us so far, readable. Values still in question are left out."""
    req = EventRequirements.model_validate(requirements or {})
    known: dict[str, str] = {}

    def add(label: str, value: object, *names: str) -> None:
        if value and not any(name in unusable for name in names):
            known[label] = str(value)

    add("Event name", req.title, "title")
    add("Type", " > ".join(filter(None, (req.category, req.subcategory))), "category")
    add("Organizer", req.organizer_name, "organizer")
    dates = resolve_dates(req.date or "", today or date.today())
    if dates:
        add("Date", date_label(dates.start) if dates.end == dates.start else f"{date_label(dates.start)} to {date_label(dates.end)}", "date")
    add("Starts", req.start_time and _clock_text(req.start_time), "start_time")
    add("Ends", req.end_time and _clock_text(req.end_time) + (" the next day" if req.ends_next_day else ""), "end_time")
    add("Location", req.location, "location")
    add("Host", req.host_name, "host_name")
    add("Contact number", req.contact_number, "contact_number")
    add("Invitations", req.invitation_type and _INVITATIONS[req.invitation_type], "invitation_type")
    add("Card design", req.card_name, "card")
    if req.rsvp is not None and req.invitation_type != "PRINT":
        last = resolve_dates(req.rsvp_last_date or "", today or date.today())
        until = f", until {date_label(last.start)}" if req.rsvp and last and "rsvp_last_date" not in unusable else ""
        add("RSVP", ("Yes" if req.rsvp else "No") + until, "rsvp")
    if req.food is not None and req.invitation_type != "PRINT":
        add("Food preference", ("Yes: " + ", ".join(req.food_options) if req.food_options else "Yes") if req.food else "No", "food")
    if req.session_choice == "SINGLE":
        add("Sessions", f"One ('{get_settings().default_session_name}')", "session_choice")
    elif req.sessions:
        add("Sessions", "; ".join(
            f"{s.name} {_clock_text(s.start_time)}-{_clock_text(s.end_time)}" if s.start_time and s.end_time else s.name for s in req.sessions
        ), "sessions")
    elif req.session_choice:
        add("Sessions", "Several", "session_choice")
    add("Expected guests", req.expected_guests, "expected_guests")
    if req.description_choice == "NONE":
        add("Description", "None", "description")
    elif req.description_choice == "TEXT":
        add("Description", req.description, "description")
    return known


def render(questions: list[Question], known: dict[str, str], lead: str = "", total_missing: int | None = None) -> str:
    """The questions as text, for a screen or log that shows no buttons."""
    remaining_count = total_missing if total_missing is not None else len(questions)
    done_count = len(known)
    total_count = done_count + remaining_count
    pct = round((done_count / total_count) * 100) if total_count > 0 else 0
    asking = ", ".join(q.header for q in questions[:4])

    if lead:
        intro = lead
    elif len(questions) == 1 and questions[0].id == "organizer":
        intro = "First, let's pick the **Organizer** for this event (we'll complete the remaining details right after)."
    elif done_count == 0:
        intro = f"Happy to help you set this up! To get started, please share **{asking}** below."
    else:
        recent = ", ".join(f"**{k}**" for k in list(known.keys())[-3:])
        more = f" ({remaining_count} field{'s' if remaining_count != 1 else ''} remaining)" if remaining_count > len(questions) else ""
        intro = f"Got it — I've saved {recent} (**{pct}% complete**). Next, I need **{asking}**{more}:"

    parts = [intro]
    if known:
        parts.append("So far I have:\n" + "\n".join(f"- {label}: {value}" for label, value in known.items()))
    lines = []
    for number, question in enumerate(questions, start=1):
        lines.append(f"{number}. {question.text}")
        if question.options:
            choices = " | ".join(option.label for option in question.options)
            lines.append(f"   Options: {choices}" + (" | or type your own" if question.allow_custom else ""))
    parts.append("\n".join(lines))
    return "\n\n".join(parts)
