"""The host's contact number: 10 digits, as the platform's forms require (a +91 or leading 0 is accepted and removed)."""

import re

_CANDIDATE = re.compile(r"(?<![\w.])\+?\d(?:[\s-]?\d){8,13}(?![\w])")
_AFTER_CUE = re.compile(r"\b(?:contact(?:\s+(?:number|no\.?))?|phone(?:\s+(?:number|no\.?))?|mobile|call)\b\s*(?:is|:|on|at)?\s*(\+?\d(?:[\s-]?\d){3,13})", re.IGNORECASE)
_DATE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.]\d{1,2}[/.]\d{4}")


def normalise_phone(raw: str) -> str:
    """The digits of a number, without the country code or leading zero."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) > 10 and digits.startswith(("91", "0")):
        digits = digits[2:] if digits.startswith("91") else digits[1:]
    return digits


def is_valid_phone(value: str) -> bool:
    return bool(re.fullmatch(r"\d{10}", value or ""))


def find_phone(text: str) -> tuple[str, str] | None:
    """(the user's wording, the digits) of a contact number in the text.

    A number written after "contact", "phone", "mobile" or "call" is returned even when it is the wrong length, so it can be
    asked about; any other run of digits counts only when it is a 10-digit number.
    """
    cleaned = _DATE.sub(" ", text or "")
    cued = _AFTER_CUE.search(cleaned)
    if cued:
        return cued[1].strip(), normalise_phone(cued[1])
    for match in _CANDIDATE.finditer(cleaned):
        if is_valid_phone(normalise_phone(match[0])):
            return match[0].strip(), normalise_phone(match[0])
    return None
