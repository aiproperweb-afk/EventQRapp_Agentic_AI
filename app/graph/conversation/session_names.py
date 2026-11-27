"""Session names the user asked the assistant to suggest. They are only offered: they enter the event when the user accepts them.

The model proposes names and nothing else; the times are shared out by rule (planning/validation.py).
"""

import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from app.prompts.planning import SESSION_FACTS_MESSAGE, SESSION_NAMES_SYSTEM_PROMPT
from app.schemas.plan import SessionNameSuggestions

ATTEMPTS = 2
NAME_LENGTH = 60
# a suggested name may not bring in facts nobody gave (numbers, people, prices, links), nor characters that split a session list
_UNSUPPORTED_CLAIM = re.compile(
    r"\d|[$₹€£\[\]{}<>@;,:\n]|https?|www\.|\b(?:by|dr|prof|mr|mrs|ms|free|rs|inr|usd|rupees|prizes?|lunch|dinner|refreshments)\b", re.IGNORECASE
)


def _usable(names: list[str], count: int, facts: str) -> bool:
    if len(names) != count or len({name.casefold() for name in names}) != count:
        return False
    for name in names:
        if not name or len(name) > NAME_LENGTH:
            return False
        if any(claim.lower() not in facts.lower() for claim in _UNSUPPORTED_CLAIM.findall(name)):
            return False
    return True


def suggest_names(model: BaseChatModel, title: str, category: str, count: int) -> tuple[list[str], list[str]]:
    """(exactly `count` usable names or none, what went wrong)."""
    facts = f"{title} {category}"
    prompt = [
        SystemMessage(content=SESSION_NAMES_SYSTEM_PROMPT),
        HumanMessage(content=SESSION_FACTS_MESSAGE.format(title=title, category=category, count=count)),
    ]
    errors: list[str] = []
    for _ in range(ATTEMPTS):
        try:
            result = model.with_structured_output(SessionNameSuggestions).invoke(prompt)
            names = [" ".join(name.split()).strip(" .\"'") for name in SessionNameSuggestions.model_validate(result, from_attributes=True).names]
        except Exception as exc:  # noqa: BLE001 - a suggestion is optional; the user can list the sessions instead
            errors.append(f"Session suggestion error: {type(exc).__name__}")
            continue
        if _usable(names, count, facts):
            return names, errors
        prompt.append(HumanMessage(content=f"Give exactly {count} different short names, with no numbers, people or punctuation."))
    return [], errors
