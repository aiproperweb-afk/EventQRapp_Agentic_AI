"""The card design: the one made for the kind of event is used, of several the user chooses, and with none no card is sent."""

from app.graph.conversation.answers import read_answer
from app.graph.conversation.platform_match import match_platform_details
from app.schemas.tools import Category, Subcategory
from app.services.platform import Platform
from app.tools.custom.cards import cards_for

PERSONAL = Category(id="c1", name="Personal", subcategories=(Subcategory(id="s1", name="Birthday"), Subcategory(id="s2", name="Haldi")))
KNOWN = {"title": "Aanya turns two", "category": "Personal", "subcategory": "Birthday", "invitation_type": "DIGITAL"}


def card(number: str, sub: str | None = "s1", **more) -> dict:
    return {"_id": number, "name": f"Card {number}", "categoryId": {"_id": "c1"}, "subcategoryId": sub, **more}


class Cards(Platform):
    def __init__(self, *shown: dict) -> None:
        self.shown = list(shown)

    def categories(self):
        return [PERSONAL]

    def cards(self):
        return self.shown


def match(requirements, *shown):
    return match_platform_details(requirements, Cards(*shown), "")


def test_the_only_card_is_used_without_asking():
    requirements, problems = match(KNOWN, card("1"), card("9", "s2"))
    assert (requirements["card_id"], requirements["card_name"]) == ("1", "Card 1") and "card" not in problems


def test_of_several_cards_the_user_chooses_by_name_or_pick():
    requirements, problems = match(KNOWN, card("1"), card("2"))
    assert requirements["card_id"] is None
    assert [o["value"] for o in problems["card"]["options"]] == ["1", "2"]
    for said in ("2", "card 2"):
        changes, _ = read_answer("card", said, requirements, None)
        chosen, problems = match({**requirements, **changes}, card("1"), card("2"))
        assert chosen["card_id"] == "2" and "card" not in problems


def test_with_no_card_nothing_is_asked_or_chosen():
    requirements, problems = match(KNOWN, card("9", "s2"))
    assert requirements["card_id"] is None and "card" not in problems


def test_a_choice_that_no_longer_fits_the_kind_of_event_is_dropped():
    requirements, _ = match({**KNOWN, "card_choice": "1"}, card("1"), card("2"))
    changed, problems = match({**requirements, "subcategory": "Haldi", "subcategory_id": None}, card("1"), card("2"), card("9", "s2"))
    assert changed["card_id"] == "9" and "card" not in problems


def test_cards_the_platform_would_refuse_are_not_offered():
    shown = [
        card("1", isPublished=False),
        card("2", ownerId="somebody-else"),
        card("3", templateData={"uploaded": True}),
        card("4", templateData={"titleMaxChars": 5}),
        card("5", ownerId="me"),
        card("6", None),
    ]
    assert [c[0] for c in cards_for(shown, "c1", "s1", "me", "PRINT", "A long title")] == ["5"]
    # with no card for the subcategory, those for the whole category are meant
    assert [c[0] for c in cards_for(shown, "c1", "s2", "me", "PRINT", "A long title")] == ["6"]
