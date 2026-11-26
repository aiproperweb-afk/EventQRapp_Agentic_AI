"""Deterministic reading of the dates and times a user writes. Nothing here guesses: a phrase it cannot read gives no result."""

import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONTHS.update({name[:3]: number for name, number in list(_MONTHS.items())})
_MONTHS["sept"] = 9
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

_MONTH = r"(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b\.?"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_JOIN = r"\s*(?:-|–|to|and|until|till)\s*"

_DATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (kind, re.compile(pattern, re.IGNORECASE))
    for kind, pattern in (
        ("iso", r"\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b"),
        ("days_month", rf"\b(?P<d>{_DAY}){_JOIN}(?P<d2>{_DAY})\s+(?:of\s+)?(?P<mon>{_MONTH})(?:,?\s*(?P<y>\d{{4}}))?"),
        ("month_days", rf"\b(?P<mon>{_MONTH})\s+(?P<d>{_DAY}){_JOIN}(?P<d2>{_DAY})(?![\d:])(?!\s*[ap]\.?m)(?:,?\s*(?P<y>\d{{4}}))?"),
        ("day_month", rf"\b(?P<d>{_DAY})\s+(?:of\s+)?(?P<mon>{_MONTH})(?:,?\s*(?P<y>\d{{4}}))?"),
        ("month_day", rf"\b(?P<mon>{_MONTH})\s+(?P<d>{_DAY})(?![\d:])(?:,?\s*(?P<y>\d{{4}}))?"),
        ("numeric", r"\b(?P<d>\d{1,2})[/.](?P<m>\d{1,2})[/.](?P<y>\d{4})\b"),
        ("relative", r"\b(?P<rel>day after tomorrow|tomorrow|today|(?:next|this)\s+(?:" + "|".join(_WEEKDAYS) + r"))\b"),
    )
)

_CLOCK = r"(?:[01]?\d|2[0-3])(?::[0-5]\d)?\s*(?:[ap]\.?m\.?(?![a-z]))?"
_TIME_RANGE = re.compile(rf"(?<![\d:/.-])(?P<a>{_CLOCK})\s*(?:-|–|to|until|till)\s*(?P<b>{_CLOCK})(?![\d:/-])", re.IGNORECASE)
_ENDS = re.compile(r"(?:\b(?:end(?:s|ing)?(?:\s+time)?(?:\s+(?:is|at|by))?|finish(?:es|ing)?(?:\s+(?:at|by))?|clos(?:es|ing)(?:\s+at)?|till|until|up ?to)\b\s*:?\s*)$", re.IGNORECASE)
# a bare "6:00" could be morning or evening: hours people use for both, written without am/pm or a leading zero
_EITHER_HALF = re.compile(r"^[1-7](?::[0-5]\d)?$")
_TIME_SINGLE = re.compile(
    r"(?<![\d:/.-])(?P<a>(?:(?:[01]?\d|2[0-3]):[0-5]\d\s*(?:[ap]\.?m\.?(?![a-z]))?|(?:1[0-2]|0?[1-9])\s*[ap]\.?m\.?(?![a-z]))|\bnoon\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ResolvedDates:
    start: date
    end: date
    assumptions: tuple[str, ...] = field(default_factory=tuple)


def _find_dates(text: str) -> list[tuple[int, int, str, re.Match[str]]]:
    """Every date written in the text, in order, without overlaps (the more specific pattern wins)."""
    found: list[tuple[int, int, str, re.Match[str]]] = []
    for kind, pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            if all(match.end() <= start or match.start() >= end for start, end, _, _ in found):
                found.append((match.start(), match.end(), kind, match))
    return sorted(found, key=lambda item: item[0])


def find_date_phrase(text: str) -> str | None:
    """The user's own words for the event date (a single date, or a range joined by "to", "-" and the like)."""
    found = _find_dates(text)
    if not found:
        return None
    start, end = found[0][0], found[0][1]
    if len(found) > 1 and re.fullmatch(_JOIN, text[end : found[1][0]], re.IGNORECASE):
        end = found[1][1]
    return text[start:end].strip().rstrip(".,")


def _build(day: str, month: int, year: str | None, today: date, notes: list[str]) -> date | None:
    number = int(re.match(r"\d+", day).group())  # type: ignore[union-attr]
    try:
        if year:
            return date(int(year), month, number)
        candidate = date(today.year, month, number)
        if candidate < today:
            candidate = date(today.year + 1, month, number)
        notes.append(f"No year was given, so {candidate:%d %B %Y} is assumed.")
        return candidate
    except ValueError:
        return None


def resolve_dates(phrase: str, today: date) -> ResolvedDates | None:
    """Turn a date phrase into calendar dates; None when it cannot be read or is not a real date."""
    found = _find_dates(phrase or "")
    if not found:
        return None
    notes: list[str] = []
    values: list[date] = []
    for _, _, kind, match in found[:2]:
        parts = match.groupdict()
        if kind == "relative":
            words = parts["rel"].lower().split()
            if words[-1] in _WEEKDAYS:
                ahead = (_WEEKDAYS.index(words[-1]) - today.weekday()) % 7
                if words[0] == "next" and ahead == 0:
                    ahead = 7
                value = today + timedelta(days=ahead)
            else:
                value = today + timedelta(days={"today": 0, "tomorrow": 1}.get(" ".join(words), 2))
            notes.append(f"'{parts['rel']}' is read as {value:%d %B %Y}.")
            values.append(value)
            continue
        if kind in ("iso", "numeric"):
            try:
                values.append(date(int(parts["y"]), int(parts["m"]), int(parts["d"])))
            except ValueError:
                return None
            if kind == "numeric":
                notes.append("A numeric date is read as day/month/year.")
            continue
        month = _MONTHS[parts["mon"].lower().rstrip(".")]
        for day in (parts["d"], parts.get("d2")):
            if day is None:
                continue
            value = _build(day, month, parts.get("y"), today, notes)
            if value is None:
                return None
            values.append(value)
    start, end = values[0], values[-1]
    if end < start:
        return None
    return ResolvedDates(start, end, tuple(dict.fromkeys(notes)))


def _clock(value: str, meridiem_hint: str | None = None) -> time | None:
    cleaned = value.lower().replace(".", "").strip()
    if cleaned == "noon":
        return time(12, 0)
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)?", cleaned)
    if not match:
        return None
    hour, minute, meridiem = int(match[1]), int(match[2] or 0), match[3] or meridiem_hint
    if meridiem:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    return time(hour, minute) if hour < 24 else None


def _without_dates(text: str) -> str:
    for start, end, _, _ in reversed(_find_dates(text)):
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def _time_match(text: str) -> re.Match[str] | None:
    cleaned = _without_dates(text)
    for match in _TIME_RANGE.finditer(cleaned):
        # "10 to 20" is not a time: one side has to look like a clock reading
        if re.search(r"[ap]\.?m|:", match["a"] + match["b"], re.IGNORECASE):
            return match
    return _TIME_SINGLE.search(cleaned)


def find_time_phrase(text: str) -> str | None:
    """The user's own words for the event time ("10am to 5pm", "18:30")."""
    match = _time_match(text or "")
    return match.group(0).strip().rstrip(".") if match else None


def resolve_times(phrase: str) -> tuple[time, time | None] | None:
    """Start and (when given) end time from a time phrase."""
    match = _time_match(phrase or "")
    if not match:
        return None
    parts = match.groupdict()
    if parts.get("b") is None:
        start = _clock(parts["a"])
        return (start, None) if start else None
    end = _clock(parts["b"])
    end_meridiem = re.search(r"([ap])\.?m", parts["b"], re.IGNORECASE)
    has_own = re.search(r"[ap]\.?m", parts["a"], re.IGNORECASE)
    hint = None
    if end_meridiem and not has_own and ":" not in parts["a"]:
        hint = f"{end_meridiem[1].lower()}m"
    start = _clock(parts["a"], hint)
    # "10 to 5pm": ten in the morning, not at night
    if start and end and hint == "pm" and start >= end:
        start = _clock(parts["a"], "am")
    return (start, end) if start and end else None


def clock_label(value: time) -> str:
    return f"{value:%I:%M %p}".lstrip("0")


def date_label(value: date) -> str:
    return f"{value:%A}, {value.day} {value:%B %Y}"


def _unclear(clock: str, other: str | None = None) -> bool:
    if not _EITHER_HALF.match(clock.strip()):
        return False
    # "6:00 to 18:00" is clearly a 24-hour clock
    return not (other and re.match(r"^(?:1[3-9]|2[0-3])", other.strip()))


def _halves(value: time) -> tuple[time, time]:
    hour = value.hour % 12
    return time(hour, value.minute), time(hour + 12, value.minute)


@dataclass(frozen=True)
class ReadTimes:
    """The times written in a text. An entry of `unclear` holds the two readings of a time that could be morning or evening."""

    start: time | None = None
    end: time | None = None
    unclear: dict[str, tuple[time, time]] = field(default_factory=dict)


def read_times(text: str) -> ReadTimes:
    """Start and end times as the user gave them. A single time is the start unless the words before it say it is the end."""
    cleaned = _without_dates(text or "")
    found: dict[str, time] = {}
    unclear: dict[str, tuple[time, time]] = {}

    def keep(name: str, value: time | None, written: str, other: str | None = None) -> None:
        if value is None or name in found or name in unclear:
            return
        if _unclear(written, other):
            unclear[name] = _halves(value)
        else:
            found[name] = value

    for match in _TIME_RANGE.finditer(cleaned):
        a, b = match["a"], match["b"]
        if not re.search(r"[ap]\.?m|:", a + b, re.IGNORECASE):
            continue
        times = resolve_times(match.group(0))
        if not times:
            continue
        meridiem = re.search(r"[ap]\.?m", b, re.IGNORECASE)
        # "6 to 8pm" says which half of the day both are in
        keep("start", times[0], "" if meridiem else a, b)
        keep("end", times[1], b, a)
        return ReadTimes(found.get("start"), found.get("end"), unclear)
    for match in _TIME_SINGLE.finditer(cleaned):
        name = "end" if _ENDS.search(cleaned[: match.start()]) else "start"
        keep(name, _clock(match["a"]), match["a"])
    return ReadTimes(found.get("start"), found.get("end"), unclear)


def date_choices(phrase: str, today: date) -> list[tuple[str, str]] | None:
    """None when a date phrase means exactly one thing. Otherwise the readings to choose from, as (ISO value, label).

    Unclear: no year, "next Friday", and numbers such as 03/04/2027 that could be day/month or month/day.
    """
    found = _find_dates(phrase or "")[:2]
    if not found:
        return None
    parts = [(kind, match.groupdict()) for _, _, kind, match in found]
    relative = [p for kind, p in parts if kind == "relative" and p["rel"].lower().split()[-1] in _WEEKDAYS]
    swappable = [p for kind, p in parts if kind == "numeric" and int(p["d"]) <= 12 and int(p["m"]) <= 12 and p["d"] != p["m"]]
    no_year = [p for kind, p in parts if kind not in ("iso", "numeric", "relative") and not p.get("y")]
    if not (relative or swappable or no_year):
        return None
    resolved = resolve_dates(phrase, today)
    if resolved is None:
        return None

    def option(start: date, end: date) -> tuple[str, str]:
        if end == start:
            return start.isoformat(), date_label(start)
        return f"{start.isoformat()} to {end.isoformat()}", f"{date_label(start)} to {date_label(end)}"

    readings = [(resolved.start, resolved.end)]
    try:
        if swappable:
            p = swappable[0]
            other = date(int(p["y"]), int(p["d"]), int(p["m"]))
            readings.append((other, other))
        elif relative:
            readings.append((resolved.start + timedelta(days=7), resolved.end + timedelta(days=7)))
        else:
            years = {int(p["y"]) for _, p in parts if p.get("y")}
            if years:  # "2 March to 3 March 2027": the year that was written is the first reading
                year = years.pop()
                readings.insert(0, (resolved.start.replace(year=year), resolved.end.replace(year=year)))
            else:
                readings.append((resolved.start.replace(year=resolved.start.year + 1), resolved.end.replace(year=resolved.end.year + 1)))
    except ValueError:  # 29 February has no next year's twin
        pass
    return [option(start, end) for start, end in dict.fromkeys(readings) if end >= start]
