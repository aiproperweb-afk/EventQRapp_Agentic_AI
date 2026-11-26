"""A description the user asked the assistant to suggest. It is only offered: it enters the event when the user accepts it."""

import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from app.prompts.planning import (
    DESCRIPTION_FACTS_MESSAGE,
    DESCRIPTION_SUGGESTION_SYSTEM_PROMPT,
)
from app.schemas.plan import DESCRIPTION_MAX_LENGTH, PlanSuggestions

ATTEMPTS = 2
# a suggestion may not smuggle in facts nobody gave (numbers, prices, blanks to fill in)
_UNSUPPORTED_CLAIM = re.compile(r"\d|[$₹€£\[\]{}<>]|\b(?:free|rs|inr|usd|rupees|prizes?|speakers?|refreshments|lunch|dinner)\b", re.IGNORECASE)


def suggest(model: BaseChatModel, title: str, category: str, location: str) -> tuple[str, list[str]]:
    """(a usable suggestion or "", what went wrong)."""
    facts = f"{title} {category} {location}"
    prompt = [
        SystemMessage(content=DESCRIPTION_SUGGESTION_SYSTEM_PROMPT),
        HumanMessage(content=DESCRIPTION_FACTS_MESSAGE.format(title=title, category=category, location=location)),
    ]
    errors: list[str] = []
    for _ in range(ATTEMPTS):
        try:
            result = model.with_structured_output(PlanSuggestions).invoke(prompt)
            text = (PlanSuggestions.model_validate(result, from_attributes=True).description or "").strip()
        except Exception as exc:  # noqa: BLE001 - a suggestion is optional; the user can type one instead
            errors.append(f"Description suggestion error: {type(exc).__name__}")
            continue
        claims = [m for m in _UNSUPPORTED_CLAIM.findall(text) if m.lower() not in facts.lower()]
        if text and len(text) <= DESCRIPTION_MAX_LENGTH and not claims:
            return text, errors
        prompt.append(HumanMessage(content=f"Too long or it adds facts that were not given. At most {DESCRIPTION_MAX_LENGTH} characters, no numbers."))
    return "", errors
