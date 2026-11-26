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
