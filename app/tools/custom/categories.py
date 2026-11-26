"""The platform's category list, and matching the user's words to it. Ids come from the list and nowhere else."""

import re
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.schemas.tools import Category, Subcategory
from app.tools.custom.backend import BackendClient, BackendError

MAX_OPTIONS = 15


def search_categories(client: BackendClient) -> list[Category]:
    """The active categories this user may choose, each with its active subcategories."""
    data = client.get("/api/v1/categories")
    if not isinstance(data, list):
        raise BackendError("BAD_RESPONSE", "The category list could not be read.")
    categories = []
    for item in data:
        try:
            category = Category.model_validate(item)
        except ValidationError:
            continue
        if item.get("isActive") is False:
            continue
        categories.append(category.model_copy(update={"subcategories": tuple(s for s in category.subcategories if s.active)}))
    return categories


def _words(text: str) -> frozenset[str]:
    """Lower-case words with a plural ending removed, so "Conferences" matches "conference"."""
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[a-z0-9]+", (text or "").lower()))


@dataclass(frozen=True)
class CategoryMatch:
    category: Category | None = None
    subcategory: Subcategory | None = None
    # what still has to be chosen ("category" or "subcategory"), and from which names
    ask: str | None = None
    options: list[str] = field(default_factory=list)
    # False when the user's words only partly name the match, so it has to be confirmed
    certain: bool = True


def _candidates(categories: list[Category], text: str) -> list[tuple[Category, Subcategory | None]]:
    """Best matches for `text`: the same words first, then one name containing the other."""
    wanted = _words(text)
    if not wanted:
        return []
    everything: list[tuple[Category, Subcategory | None, frozenset[str]]] = []
    for category in categories:
        everything.append((category, None, _words(category.name)))
        everything.extend((category, sub, _words(sub.name)) for sub in category.subcategories)
    exact = [(c, s) for c, s, words in everything if words == wanted]
    if exact:
        return exact
    return [(c, s) for c, s, words in everything if words and (words <= wanted or wanted <= words)]


def match_category(categories: list[Category], category_text: str | None, subcategory_text: str | None) -> CategoryMatch:
    """The category (and subcategory, when the category has any) meant by the user's words, or what to ask."""
    top = [c.name for c in categories][:MAX_OPTIONS]
    # an option offered as "Parent > Kind" can be answered with the same words
    if category_text and ">" in category_text:
        category_text, _, subcategory_text = (part.strip() for part in category_text.partition(">"))
    found = _candidates(categories, category_text or "")
    parents = {c.id for c, _ in found}
    if len(parents) != 1:
        # the subcategory words alone may settle it ("Wedding")
        found = _candidates(categories, subcategory_text or "") if not found else found
        parents = {c.id for c, _ in found}
    if len(parents) != 1:
        options = list(dict.fromkeys(f"{c.name} > {s.name}" if s else c.name for c, s in found))[:MAX_OPTIONS]
        return CategoryMatch(ask="category", options=options or top)

    category, kind = found[0]
    said = _words(category_text or "") | _words(subcategory_text or "")
    # every word of the matched name was said: "tech conference" names Conference, "awards" does not name "Awards Night"
    if not (_words(category.name) <= said or any(_words(s.name) <= said for s in category.subcategories if _words(s.name))):
        label = f"{category.name} > {kind.name}" if kind else category.name
        return CategoryMatch(ask="category", options=list(dict.fromkeys([label, *top]))[:MAX_OPTIONS], certain=False)
    if not category.subcategories:
        return CategoryMatch(category=category)
    for text in (subcategory_text, category_text):
        wanted = _words(text or "")
        if not wanted:
            continue
        same = [s for s in category.subcategories if _words(s.name) == wanted] or [
            s for s in category.subcategories if _words(s.name) and _words(s.name) <= wanted
        ]
        if len(same) == 1:
            return CategoryMatch(category=category, subcategory=same[0])
    if len(category.subcategories) == 1:
        return CategoryMatch(category=category, subcategory=category.subcategories[0])
    return CategoryMatch(category=category, ask="subcategory", options=[s.name for s in category.subcategories][:MAX_OPTIONS])


def names_in(categories: list[Category], text: str) -> str | None:
    """The one category or subcategory name written in `text`, if exactly one is."""
    said = _words(text)
    names = [name for c in categories for name in (c.name, *(s.name for s in c.subcategories)) if _words(name) and _words(name) <= said]
    longest = max((len(_words(n)) for n in names), default=0)
    best = list(dict.fromkeys(n for n in names if len(_words(n)) == longest))
    return best[0] if len(best) == 1 else None
