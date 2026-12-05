"""Reads the user's answers to the questions. No model is involved: an answer is a chosen option or typed text, checked by rule.

An answer that cannot be read is not applied; the question is asked again with the reason.
"""

import re
from datetime import date
from typing import Any

from app.graph.conversation.grounding import candidate, parse_sessions, split_options
from app.graph.planning.validation import in_time_order, suggested_sessions
from app.utils.dates import clock_label, date_choices, find_date_phrase, read_times
from app.utils.phone import normalise_phone

Update = tuple[dict[str, Any], dict[str, Any] | None]

_YES = re.compile(r"^(?:y|yes|yeah|yep|sure|ok(?:ay)?)(?:\s+please)?\b", re.IGNORECASE)
_NO = re.compile(r"^(?:n|no|nope|not needed|no need)(?:\s+thank(?:s| you))?\b", re.IGNORECASE)
_NOT_AN_ANSWER = re.compile(r"^(?:none|nothing|skip|later|not sure|unsure|no idea|i\s+(?:do\s*n[o']t|dont)\s+know|don'?t\s+know|\?+)[.!]?$", re.IGNORECASE)
_OPTION_TIME = re.compile(r"^(?P<next>next:)?(?P<clock>(?:[01]\d|2[0-3]):[0-5]\d)$")
_NEXT_DAY = re.compile(r"\b(?:the\s+)?next\s+day\b|\bfollowing\s+day\b", re.IGNORECASE)
_SUGGEST = re.compile(r"^(?:please )?suggest(?: them| some| the sessions| sessions| session names| names)?(?: for me)?$")
_USE = ("use", "use this", "use these", "use it", "use them")
_LIST_THEM = ("none", "no", "i will list them", "i'll list them", "list them")
_OBJECT_ID = re.compile(r"^[0-9a-fA-F]{24}$")
_WHOLE_TIME = re.compile(
    r"^(?:at\s+)?(?:\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?|noon)(?:\s*(?:-|–|to|until|till)\s*(?:\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?|noon))?"
    r"(?:\s+(?:the\s+)?(?:next|following)\s+day)?\.?$",
    re.IGNORECASE,
)


# what a session list leaves behind when it is replaced
_NO_SESSIONS: dict[str, Any] = {
    "sessions": [], "session_count": None, "sessions_suggestion": None, "suggested_session_names": [], "session_order_confirmed": False,
}


def _plain(text: str) -> str:
    return " ".join((text or "").casefold().replace("&", " and ").split()).strip(" .!\"'")


def match_option(question: dict[str, Any], text: str, by_number: bool = True) -> str | None:
    """The value of the option `text` names (its value, its label or, for a list of choices, its number)."""
    wanted = _plain(text)
    options = question.get("options") or []
    for option in options:
        if wanted in (_plain(option["value"]), _plain(option["label"])):
            return option["value"]
    if by_number and question.get("type") == "choice" and wanted.isdigit() and 1 <= int(wanted) <= len(options):
        return options[int(wanted) - 1]["value"]
    return None


_GENERIC_OPTION_LABELS = {"skip", "yes", "no", "none", "both", "use", "use this", "use these", "use it"}


def match_answers_in_text(pending: list[dict[str, Any]], text: str, already: dict[str, str]) -> dict[str, str]:
    """Match a multi-part spoken or typed reply against multiple pending questions by rule."""
    plain = _plain(text)
    if not plain or not pending:
        return {}
    found: dict[str, str] = {}
    open_ids = {q["id"] for q in pending if q["id"] not in already}

    for q in pending:
        qid = q["id"]
        if qid not in open_ids:
            continue
        # Match non-generic option labels/values anywhere inside the spoken/typed text
        options = sorted(q.get("options") or [], key=lambda o: len(_plain(o.get("label", ""))), reverse=True)
        for opt in options:
            label = _plain(opt.get("label", ""))
            if not label or label in _GENERIC_OPTION_LABELS:
                continue
            if re.search(rf"(?<!\w){re.escape(label)}(?!\w)", plain):
                found[qid] = opt["value"]
                break

    if "description" in open_ids and "description" not in found:
        if re.search(r"\b(?:suggest(?:\s+one|\s+a\s+description|\s+for\s+me)?|description\s+suggest|auto[- ]?generate(?:\s+description)?)\b", plain):
            found["description"] = "SUGGEST"
        elif re.search(r"\b(?:no\s+description|skip\s+description|description\s+(?:skip|none)|without\s+(?:a\s+)?description)\b", plain):
            found["description"] = "NONE"

    if "expected_guests" in open_ids and "expected_guests" not in found:
        if re.search(r"\b(?:skip\s+(?:the\s+)?guests?|guests?\s+skip|no\s+guests?|skip\s+guest\s+count)\b", plain):
            found["expected_guests"] = "SKIP"
        elif guest_m := re.search(r"\b(\d{1,6})\s*(?:guests?|people|persons?|attendees?)\b", plain):
            found["expected_guests"] = guest_m.group(1)

    if "end_time" in open_ids and "end_time" not in found:
        end_m = re.search(r"\b(?:end(?:s|ing)?(?:\s+time)?(?:\s+is|\s+at)?\s*:?\s*)(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)|noon)\b", plain)
        if not end_m:
            end_m = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)|noon)\s+(?:end(?:s|ing)?)\b", plain)
        if end_m:
            times = read_times(end_m.group(1))
            if times.start:
                found["end_time"] = f"{times.start:%H:%M}"

    if "start_time" in open_ids and "start_time" not in found:
        start_m = re.search(r"\b(?:start(?:s|ing)?(?:\s+time)?(?:\s+is|\s+at)?\s*:?\s*)(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)|noon)\b", plain)
        if not start_m:
            start_m = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)|noon)\s+(?:start(?:s|ing)?)\b", plain)
        if start_m:
            times = read_times(start_m.group(1))
            if times.start:
                found["start_time"] = f"{times.start:%H:%M}"

    return found


def is_whole_answer(name: str, text: str) -> bool:
    """Whether a typed message, taken as a whole, can only be the answer to the one question about `name`."""
    answer = text.strip().rstrip(".!")
    if name in ("start_time", "end_time"):
        return bool(_WHOLE_TIME.match(answer))
    if name in ("date", "rsvp_last_date"):
        return find_date_phrase(answer) == answer
    if name == "expected_guests":
        return bool(re.fullmatch(r"(?:about |around )?[\d,]+(?: guests| people)?|skip|not sure", answer, re.IGNORECASE))
    if name == "contact_number":
        return bool(re.fullmatch(r"\+?[\d\s-]+", answer))
    if name in ("invitation_type", "rsvp", "food", "session_choice", "session_order"):
        return len(answer.split()) <= 4 and read_answer(name, answer, {}, date.today())[1] is None
    if name == "sessions":
        return bool(_SUGGEST.match(_plain(answer))) or parse_sessions(answer)[1] is None
    if name == "sessions_confirm":
        plain = _plain(answer)
        return plain in _USE or plain in _LIST_THEM or bool(_YES.fullmatch(plain)) or parse_sessions(answer)[1] is None
    # free text: the only question asked is what it answers
    return name in ("food_options", "description", "description_confirm") and not _NOT_AN_ANSWER.match(answer)


def bare_value_questions(text: str) -> tuple[str, ...] | None:
    """For a message that is only a time, a date or a number: the details such a value could be. None for anything else."""
    answer = text.strip().rstrip(".!")
    if find_date_phrase(answer) == answer and answer:
        return ("date", "rsvp_last_date")
    if _WHOLE_TIME.match(answer) and not answer.isdigit():
        return ("start_time", "end_time")
    if re.fullmatch(r"\+?[\d\s,-]+", answer):
        return ("contact_number",) if len(re.sub(r"\D", "", answer)) >= 7 else ("expected_guests",)
    return None


def _again(reason: str, *options: tuple[str, str]) -> Update:
    return {}, candidate(reason, *options)


def _clock(name: str, value: str) -> Update:
    chosen = _OPTION_TIME.match(value)
    if chosen:
        update: dict[str, Any] = {name: chosen["clock"]}
        if name == "end_time":
            update["ends_next_day"] = bool(chosen["next"])
        return update, None
    times = read_times(value)
    unclear = times.unclear.get("start") or times.unclear.get("end")
    if unclear:
        return _again("Is that in the morning or the evening?", *((f"{t:%H:%M}", clock_label(t)) for t in unclear))
    first, second = times.start, times.end
    if first is None and second is None:
        return _again(f"I could not read '{value}' as a time. Write it like 6:00 PM or 18:00.")
    if first is not None and second is not None:  # "6pm to 9pm" answers both
        update = {"start_time": f"{first:%H:%M}", "end_time": f"{second:%H:%M}"}
    else:
        update = {name: f"{first or second:%H:%M}"}
    if "end_time" in update:
        update["ends_next_day"] = bool(_NEXT_DAY.search(value))
    return update, None


def _date(name: str, value: str, current: dict[str, Any], today: date) -> Update:
    phrase = find_date_phrase(value)
    if not phrase:
        return _again(f"I could not read '{value}' as a date. Write it like 2 March {today.year + 1}.")
    choices = date_choices(phrase, today)
    update: dict[str, Any] = {}
    if name == "date":  # times written with the date are taken too, so they are not asked again
        times = read_times(value)
        for key, found in (("start_time", times.start), ("end_time", times.end)):
            if found and not current.get(key):
                update[key] = f"{found:%H:%M}"
    if choices:
        return update, candidate(f"You wrote '{phrase}'. Which date exactly?", *choices)
    update[name] = phrase
    return update, None


def read_answer(name: str, value: str, current: dict[str, Any], today: date) -> Update:
    """(what the answer to `name` sets in the requirements, why it has to be asked again)."""
    value = " ".join((value or "").split()) if name not in ("sessions", "sessions_confirm") else (value or "").strip()
    plain = _plain(value)
    if not value:
        return _again("I need an answer for this.")

    if name == "organizer":
        if _OBJECT_ID.match(value):
            return {"organizer_id": value, "organizer_name": None}, None
        return {"organizer_name": value, "organizer_id": None}, None
    if name in ("title", "category", "subcategory", "location", "host_name"):
        if _NOT_AN_ANSWER.match(value):
            return _again("I need this to create the event.")
        if name == "category":
            return {"category": value, "subcategory": None, "category_id": None, "subcategory_id": None}, None
        if name == "subcategory":
            return {"subcategory": value, "subcategory_id": None}, None
        if name in ("location", "host_name") and not re.search(r"[^\W\d_]", value):
            return _again("Please give a name, not only numbers.")
        return {name: value}, None
    if name in ("date", "rsvp_last_date"):
        return _date(name, value, current, today)
    if name in ("start_time", "end_time"):
        return _clock(name, value)
    if name == "contact_number":
        digits = normalise_phone(value)
        return ({"contact_number": digits}, None) if digits else _again("That has no phone number in it.")
    if name == "card":  # matched against the platform's cards afterwards
        return {"card_choice": value, "card_id": None, "card_name": None}, None
    if name == "invitation_type":
        if re.search(r"\bboth\b", plain) or (re.search(r"\bdigital", plain) and re.search(r"\bprint", plain)):
            return {"invitation_type": "BOTH"}, None
        if re.search(r"\bdigital", plain):
            return {"invitation_type": "DIGITAL"}, None
        if re.search(r"\bprint", plain):
            return {"invitation_type": "PRINT"}, None
        return _again("Choose Digital, Printed cards or Both.")
    if name in ("rsvp", "food"):
        yes, no = _YES.match(plain), _NO.match(plain)
        if not (yes or no):
            return _again("Please answer Yes or No.")
        update: dict[str, Any] = {name: bool(yes)}
        rest = plain[yes.end() :].strip(" ,:-") if yes else ""
        if name == "food" and rest:  # "yes: veg, non-veg" also gives the choices
            update["food_options"] = split_options(value[len(value) - len(rest) :])
        return update, None
    if name == "food_options":
        options = [] if _NOT_AN_ANSWER.match(value) or _NO.match(plain) else split_options(value)
        return ({"food_options": options}, None) if options else _again("List at least one choice.")
    if name == "session_choice":
        if re.search(r"\b(?:several|multiple|many|more than one)\b", plain) or plain == "multiple":
            return {"session_choice": "MULTIPLE"}, None
        if re.search(r"\b(?:one|single)\b", plain):
            return {"session_choice": "SINGLE", **_NO_SESSIONS}, None
        sessions, problem = parse_sessions(value)
        if problem:
            return _again("Choose one session or several.")
        return _sessions(sessions), None
    if name == "sessions":
        if re.search(r"^(?:only )?(?:one|single)(?: session)?$", plain):
            return {"session_choice": "SINGLE", **_NO_SESSIONS}, None
        if _SUGGEST.match(plain):
            if not current.get("session_count"):
                return _again('Say how many sessions you want, for example "3 sessions", or list them with their times.')
            return {"session_choice": "MULTIPLE", "sessions": [], "sessions_suggestion": "ASKED", "suggested_session_names": []}, None
        sessions, problem = parse_sessions(value)
        return _again(problem) if problem else (_sessions(sessions), None)
    if name == "sessions_confirm":
        if plain in _USE or _YES.fullmatch(plain):
            accepted = suggested_sessions(current, today)
            if accepted is None:
                return _again("Those suggestions no longer fit the event. List the sessions with their times.")
            return {**_NO_SESSIONS, "session_choice": "MULTIPLE", "sessions": accepted, "session_count": len(accepted)}, None
        if plain in _LIST_THEM:
            return {"sessions_suggestion": "DECLINED", "suggested_session_names": []}, None
        sessions, problem = parse_sessions(value)
        return _again(problem) if problem else (_sessions(sessions), None)
    if name == "session_order":
        if re.search(r"\b(?:time|earliest)\b", plain):
            return {"sessions": in_time_order(current, today), "session_order_confirmed": False}, None
        if re.search(r"\b(?:listed|keep|as is)\b", plain):
            return {"session_order_confirmed": True}, None
        return _again("Choose to order the sessions by start time, or to keep them as listed.")
    if name == "expected_guests":
        if plain == "skip" or _NOT_AN_ANSWER.match(plain) or _NO.match(plain):
            return {"expected_guests_skipped": True, "expected_guests": None}, None
        numbers = re.findall(r"\d+", value.replace(",", ""))
        if len(numbers) != 1 or int(numbers[0]) < 1:
            return _again("Give one number of guests, or choose Skip.")
        return {"expected_guests": int(numbers[0])}, None
    if name in ("description", "description_confirm"):
        if plain in ("suggest", "suggest one", "suggest one for me") and name == "description":
            return {"description_choice": "SUGGEST", "description_suggestion": None}, None
        if plain in ("none", "no", "skip", "no description"):
            return {"description_choice": "NONE", "description": None}, None
        if name == "description_confirm" and (plain in ("use", "use this", "use it") or _YES.fullmatch(plain)):
            return {"description_choice": "TEXT", "description": current.get("description_suggestion")}, None
        if _NOT_AN_ANSWER.match(value) or (name == "description_confirm" and len(value) < 3):
            return _again("Type a description, or choose an option.")
        return {"description_choice": "TEXT", "description": value}, None
    return {}, None


def _sessions(sessions: list) -> dict[str, Any]:
    # the list the user gave in answer to the question is the whole list
    return {**_NO_SESSIONS, "session_choice": "MULTIPLE", "sessions": [s.model_dump() for s in sessions], "session_count": len(sessions)}
