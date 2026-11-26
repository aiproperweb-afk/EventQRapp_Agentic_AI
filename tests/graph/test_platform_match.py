"""Matching the user's words to the platform's categories."""

import pytest

from app.schemas.tools import Category
from app.tools.custom.categories import match_category, names_in
from tests.fake_backend import CATEGORIES

CATALOGUE = [Category.model_validate({**c, "subcategories": [s for s in c["subcategories"] if s["isActive"]]}) for c in CATEGORIES]


@pytest.mark.parametrize(("words", "sub", "category", "subcategory", "ask"), [
    ("Charity", None, "Charity", None, None),
    ("charities", None, None, None, "category"),
    ("Conference", None, "Corporate", "Conference", None),
    ("conferences", None, "Corporate", "Conference", None),
    ("Wedding", None, "Social", "Wedding", None),
    ("Meetup", None, "Social", "Meetup", None),
    ("Tech Conference", None, "Corporate", "Conference", None),
    ("Corporate", None, "Corporate", None, "subcategory"),
    ("Corporate", "awards", None, None, None),
    ("Corporate", "Awards & Recognition", "Corporate", "Awards & Recognition", None),
    ("Hackathon", None, None, None, "category"),
])
def test_matching(words: str, sub: str | None, category: str | None, subcategory: str | None, ask: str | None) -> None:
    found = match_category(CATALOGUE, words, sub)

    if category is None and ask is None:  # "awards" alone is not the whole name: asked again from the list
        assert found.category.name == "Corporate" and found.ask == "subcategory"
        return
    assert (found.category.name if found.category else None, found.subcategory.name if found.subcategory else None, found.ask) == (category, subcategory, ask)


def test_an_unknown_kind_offers_the_list() -> None:
    assert match_category(CATALOGUE, "Hackathon", None).options == ["Corporate", "Social", "Charity"]


def test_two_possible_places_are_both_offered() -> None:
    twice = [*CATALOGUE, Category.model_validate({"_id": "x", "name": "Family", "subcategories": [{"_id": "y", "name": "Wedding"}]})]

    found = match_category(twice, "Wedding", None)

    assert (found.ask, found.options) == ("category", ["Social > Wedding", "Family > Wedding"])


def test_a_name_written_in_the_message_is_found_when_only_one_is() -> None:
    assert names_in(CATALOGUE, "Plan our awards & recognition evening") == "Awards & Recognition"
    assert names_in(CATALOGUE, "a charity or a wedding") is None
    assert names_in(CATALOGUE, "something else") is None
