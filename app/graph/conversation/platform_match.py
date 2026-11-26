"""Matches what the user wrote to the platform: the category from its list and, for an administrator, the organizer."""

from app.schemas.requirements import EventRequirements
from app.schemas.tools import Organizer
from app.services.platform import Platform
from app.services.privacy import mask_email
from app.tools.custom.categories import match_category, names_in


def _category(req: EventRequirements, platform: Platform, text: str, problems: dict[str, str]) -> dict[str, object]:
    update: dict[str, object] = {"category_id": None, "subcategory_id": None}
    categories = platform.categories()
    if not categories:
        return update
    category_text = req.category or names_in(categories, text)
    if not category_text and not req.subcategory:
        return update  # nothing to match yet: the category is asked for as a missing detail
    found = match_category(categories, category_text, req.subcategory)
    if found.category:
        update.update(category=found.category.name, category_id=found.category.id)
        if found.subcategory:
            update.update(subcategory=found.subcategory.name, subcategory_id=found.subcategory.id)
        else:
            update["subcategory"] = None
    else:
        update["category"] = category_text
    if found.ask:
        said = req.subcategory if found.ask == "subcategory" else category_text
        lead = f"I could not match '{said}'." if said else ""
        problems[found.ask] = f"{lead} Choose one of: {', '.join(found.options)}.".strip()
    return update


def _describe(organizer: Organizer) -> str:
    # enough to tell two organizers apart without printing anyone's address
    masked = mask_email(organizer.email)
    return f"{organizer.label} ({masked})" if masked else organizer.label


def _organizer(req: EventRequirements, platform: Platform, problems: dict[str, str]) -> dict[str, object]:
    user = platform.user
    if user is None:
        return {}
    if user.role != "ADMIN":
        # an organizer's events are always their own, whatever the conversation says
        return {"organizer_id": user.user_id, "organizer_name": None}

    chosen: Organizer | None = None
    if platform.requested_organizer_id:
        chosen = platform.organizer(platform.requested_organizer_id)
        if chosen is None:
            problems["organizer"] = "I could not find that organizer."
    elif req.organizer_id:
        # already found in an earlier turn (naming a different organizer clears it, see EventRequirements.merge_with)
        chosen = platform.organizer(req.organizer_id)
        if chosen is None:
            problems["organizer"] = "That organizer is no longer available. Which organizer is it for?"
    elif req.organizer_name:
        matches = platform.find_organizers(req.organizer_name)
        wanted = req.organizer_name.casefold()
        exact = [o for o in matches or [] if wanted in (o.full_name.casefold(), o.organization_name.casefold(), o.email.casefold())]
        if len(exact) == 1:
            chosen = exact[0]
        elif matches and len(matches) == 1:
            chosen = matches[0]
        elif matches:
            problems["organizer"] = f"Several organizers match: {'; '.join(map(_describe, matches))}. Give the e-mail address."
        elif matches is None:
            problems["organizer"] = "Organizers cannot be searched right now."
        else:
            problems["organizer"] = f"No active organizer matches '{req.organizer_name}'."

    if chosen:
        return {"organizer_id": chosen.user_id, "organizer_name": chosen.label}
    problems.setdefault("organizer", "")
    return {"organizer_id": None}


def match_platform_details(requirements: dict, platform: Platform, text: str) -> tuple[dict, dict[str, str]]:
    """(the requirements with platform ids filled in, what still has to be asked with the reason)."""
    req = EventRequirements.model_validate(requirements)
    problems: dict[str, str] = {}
    update = {**_category(req, platform, text, problems), **_organizer(req, platform, problems)}
    return req.model_copy(update=update).model_dump(), problems
