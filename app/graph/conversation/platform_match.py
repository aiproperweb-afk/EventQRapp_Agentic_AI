"""Matches what the user wrote to the platform: the category from its list and, for an administrator, the organizer.

A clear match is taken; a partial one is only offered as an option for the user to confirm.
"""

from typing import Any

from app.graph.conversation.grounding import candidate, without_title
from app.schemas.requirements import EventRequirements
from app.schemas.tools import Organizer
from app.services.platform import Platform
from app.services.privacy import mask_email
from app.tools.custom.cards import cards_for
from app.tools.custom.categories import match_category, names_in

Problems = dict[str, dict[str, Any]]


def _category(req: EventRequirements, platform: Platform, text: str, problems: Problems) -> dict[str, object]:
    update: dict[str, object] = {"category_id": None, "subcategory_id": None}
    categories = platform.categories()
    if not categories:
        return update
    category_text = req.category or names_in(categories, without_title(text))
    if not category_text and not req.subcategory:
        return update  # nothing to match yet: the category is asked for as a missing detail
    found = match_category(categories, category_text, req.subcategory)
    # what was chosen earlier may have been switched off since
    active = {c.id for c in categories} | {s.id for c in categories for s in c.subcategories}
    if found.category:
        update.update(category=found.category.name, category_id=found.category.id)
        if found.subcategory:
            update.update(subcategory=found.subcategory.name, subcategory_id=found.subcategory.id)
        else:
            update["subcategory"] = None
    else:
        update["category"] = category_text if found.certain else None
    if found.ask:
        said = req.subcategory if found.ask == "subcategory" else category_text
        earlier = req.category_id if found.ask == "category" else req.subcategory_id
        if earlier and earlier not in active:
            note = f"'{said}' is no longer available."
        elif not found.certain:
            note = f"'{said}' is not exactly in the platform's list. Which one do you mean?"
        elif said and found.ask == "category":
            note = f"I could not match '{said}'."
        else:
            note = ""
        problems[found.ask] = candidate(note, *((name, name) for name in found.options))
    return update


def _describe(organizer: Organizer) -> str:
    # enough to tell two organizers apart without printing anyone's address
    masked = mask_email(organizer.email)
    return f"{organizer.label} ({masked})" if masked else organizer.label


def _organizer(req: EventRequirements, platform: Platform, problems: Problems) -> dict[str, object]:
    user = platform.user
    if user is None:
        return {}
    if user.role != "ADMIN":
        # an organizer's events are always their own, whatever the conversation says
        return {"organizer_id": user.user_id, "organizer_name": None}

    chosen: Organizer | None = None
    note, offered = "", []
    if platform.requested_organizer_id:
        chosen = platform.organizer(platform.requested_organizer_id)
        if chosen is None:
            note = "I could not find that organizer."
    elif req.organizer_id:
        # already found in an earlier turn (naming a different organizer clears it, see EventRequirements.merge_with)
        chosen = platform.organizer(req.organizer_id)
        if chosen is None:
            note = "That organizer is not available."
    elif req.organizer_name:
        matches = platform.find_organizers(req.organizer_name)
        wanted = req.organizer_name.casefold()
        exact = [o for o in matches or [] if wanted in (o.full_name.casefold(), o.organization_name.casefold(), o.email.casefold())]
        if len(exact) == 1:
            chosen = exact[0]
        elif matches:
            offered = matches
            lead = "Several organizers match" if len(matches) > 1 else "One organizer partly matches"
            note = f"{lead} '{req.organizer_name}'. Pick one or give the e-mail address."
        elif matches is None:
            note = "Organizers cannot be searched right now."
        else:
            note = f"No active organizer matches '{req.organizer_name}'."

    if chosen:
        return {"organizer_id": chosen.user_id, "organizer_name": chosen.label}
    problems["organizer"] = candidate(note, *((o.user_id, _describe(o)) for o in offered))
    return {"organizer_id": None}


def _card(req: EventRequirements, platform: Platform, problems: Problems) -> dict[str, object]:
    """The one card made for this kind of event is taken; of several the user chooses; with none the platform's standard card is used."""
    update: dict[str, object] = {"card_id": None, "card_name": None}
    # which cards fit depends on the kind of event and on how guests are invited
    if not req.category_id or not req.invitation_type or {"category", "subcategory", "organizer"} & set(problems):
        return update
    found = cards_for(
        platform.cards() or [], req.category_id, req.subcategory_id, req.organizer_id, req.invitation_type, req.title or ""
    )
    if not found:
        return update
    wanted = (req.card_choice or "").strip().casefold()
    chosen = found[0] if len(found) == 1 else next((c for c in found if wanted in (c[0].casefold(), c[1].casefold())), None)
    if chosen:
        return {"card_id": chosen[0], "card_name": chosen[1]}
    problems["card"] = candidate("There is more than one card for this kind of event.", *found)
    return update


def match_platform_details(requirements: dict, platform: Platform, text: str) -> tuple[dict, Problems]:
    """(the requirements with platform ids filled in, what still has to be asked: the reason and the choices)."""
    req = EventRequirements.model_validate(requirements)
    problems: Problems = {}
    update = {**_category(req, platform, text, problems), **_organizer(req, platform, problems)}
    matched = req.model_copy(update=update)
    return matched.model_copy(update=_card(matched, platform, problems)).model_dump(), problems
