"""The platform's card designs, and which of them are made for one kind of event.

The rule is Add Event's own (the web app's templateSuggestion): the cards made for exactly this subcategory, otherwise the cards made
for the category as a whole. With none, no card is sent and the platform uses its standard one.
"""

from typing import Any

from app.tools.custom.backend import BackendClient

TEMPLATES = "/api/v1/templates"
_PAGE = 100


def _id(value: Any) -> str:
    return str((value.get("_id") if isinstance(value, dict) else value) or "")


def search_cards(client: BackendClient) -> list[dict[str, Any]]:
    """Every invitation card this user is shown, as the platform describes it."""
    cards: list[dict[str, Any]] = []
    for page in range(1, 6):
        data = client.get(TEMPLATES, {"kind": "INVITATION", "limit": _PAGE, "page": page})
        if not isinstance(data, list):
            break
        cards.extend(item for item in data if isinstance(item, dict) and item.get("_id") and item.get("name"))
        if len(data) < _PAGE:
            break
    return cards


def _usable(card: dict[str, Any], organizer_id: str | None, invitation_type: str, title: str) -> bool:
    """Whether the platform would take this card for this event."""
    if card.get("isActive") is False or card.get("isPublished") is False:
        return False
    owner = _id(card.get("ownerId"))
    if owner and not card.get("isSystemTemplate") and owner != (organizer_id or ""):
        return False  # somebody else's private design
    data = card.get("templateData") or {}
    if invitation_type == "PRINT" and data.get("uploaded") and not data.get("dynamicDetails"):
        return False  # a fixed picture cannot be printed with each guest's details
    longest = data.get("titleMaxChars")
    return not (isinstance(longest, int) and 0 < longest < len(title))


def cards_for(
    cards: list[dict[str, Any]], category_id: str, subcategory_id: str | None, organizer_id: str | None, invitation_type: str, title: str
) -> list[tuple[str, str]]:
    """(id, name) of the cards made for this kind of event, in the platform's order."""
    usable = [c for c in cards if _id(c.get("categoryId")) == category_id and _usable(c, organizer_id, invitation_type, title)]
    exact = [c for c in usable if subcategory_id and _id(c.get("subcategoryId")) == subcategory_id]
    chosen = exact or [c for c in usable if not _id(c.get("subcategoryId"))]
    return [(str(c["_id"]), str(c["name"])) for c in chosen]
