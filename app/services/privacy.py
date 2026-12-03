"""Removes sensitive details a person types, before anything stores or reads them (history, checkpoints, the model).

Contact numbers, dates and event details are left alone: the agent needs them.
"""

import re

REMOVED = "[removed]"
_CARD = re.compile(r"(?<![\w+])\d(?:[ -]?\d){12,18}(?!\w)")
# (what to call it, pattern); a "keep" group is the cue that stays, so the sentence still reads
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, flags))
    for label, pattern, flags in (
        ("a password", r"(?P<keep>\b(?:password|passwd|pwd|passcode)\b\s*(?:is\b|was\b|:|=|-)\s*)(?!\[removed\])\S+", re.IGNORECASE),
        # Hindi and Bengali: the cue stays, what follows it goes when it looks like a secret (has Latin letters or digits), so "আমার পাসওয়ার্ড বলো" loses nothing ("मेरा पासवर्ड abc123 है" keeps "पासवर्ड" and "है")
        ("a password", r"(?P<keep>(?:पासवर्ड|পাসওয়ার্ড)\s*(?:है\s*|হল\s*|হলো\s*|:|=|-)?\s*)(?!\[removed\])(?=[^\s।]*[A-Za-z0-9])[^\s।]+", 0),
        ("a one-time code", r"(?P<keep>(?:ओटीपी|ওটিপি)\D{0,15})\d{4,8}(?!\d)", 0),
        ("an Aadhaar number", r"(?P<keep>(?:आधार|আধার)\D{0,20})\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)", 0),
        ("a one-time code", r"(?P<keep>\b(?:otp|one[- ]time (?:password|code)|verification code)\b\D{0,15})\d{4,8}\b", re.IGNORECASE),
        ("a card security code", r"(?P<keep>\b(?:cvv|cvc)\b\D{0,10})\d{3,4}\b", re.IGNORECASE),
        ("a PIN", r"(?P<keep>\b(?:upi |atm |card )pin\b\D{0,10})\d{3,8}\b", re.IGNORECASE),
        ("an Aadhaar number", r"(?P<keep>\baa?dh?aa?r\b\D{0,20})\d{4}[ -]?\d{4}[ -]?\d{4}\b", re.IGNORECASE),
        ("an Aadhaar number", r"(?<![\d+])(?<!\+\d )[2-9]\d{3}[ -]\d{4}[ -]\d{4}(?![ -]?\d)", 0),
        ("a PAN", r"\b[A-Z]{5}\d{4}[A-Z]\b", 0),
        ("a bank account number", r"(?P<keep>(?:\baccount\s*(?:number|no\.?)|\ba/c(?:\s*no\.?)?)\s*(?:is\b|:|=|-)?\s*)\d{6,18}\b", re.IGNORECASE),
        ("a bank code", r"\b[A-Z]{4}0[A-Z0-9]{6}\b", 0),
        ("a UPI id", r"\b[\w.-]{2,}@(?:ok\w+|upi|ybl|ibl|axl|paytm|apl)\b(?!\.)", re.IGNORECASE),
        ("a sign-in token", r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}", 0),
        ("a secret key", r"\b(?:sk|pk|rzp_live|rzp_test)[-_][A-Za-z0-9_-]{10,}", 0),
    )
)


def _is_card(digits: str) -> bool:
    """The check every payment card number passes (Luhn)."""
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def redact(text: str) -> tuple[str, list[str]]:
    """(the text with sensitive details removed, what kinds were removed)."""
    found: list[str] = []

    def card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        if 13 <= len(digits) <= 19 and _is_card(digits):
            found.append("a card number")
            return REMOVED
        return match[0]

    clean = _CARD.sub(card, text or "")
    for label, pattern in _PATTERNS:
        clean, count = pattern.subn(lambda m: (m.groupdict().get("keep") or "") + REMOVED, clean)
        if count:
            found.append(label)
    return clean, list(dict.fromkeys(found))


def privacy_notice(kinds: list[str]) -> str:
    return f"For your safety I removed {' and '.join(kinds)} from your message. Please never share such details here."


def mask_email(email: str) -> str:
    """"asha@example.com" -> "a***@example.com"."""
    name, at, domain = (email or "").partition("@")
    return f"{name[:1]}***@{domain}" if at and name else ""


def mask_event_id(event_id: str | None) -> str:
    """"6b1146c1ef92e909be10f54a" -> "EVT_F54A"."""
    return f"EVT_{event_id[-4:].upper()}" if event_id else ""
