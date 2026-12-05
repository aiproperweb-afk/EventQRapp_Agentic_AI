"""A whole conversation with two cards for the kind of event: asked, chosen, shown in the plan and sent with the event."""

from tests.api.harness import COMPLETE, Harness
from tests.fake_backend import CORPORATE


def card(number: str, name: str) -> dict:
    return {"_id": f"67000000000000000000000{number}", "name": name, "categoryId": {"_id": CORPORATE}, "subcategoryId": "661000000000000000000001"}


def approve(api: Harness, body: dict) -> dict:
    option = next(o["value"] for o in body["questions"][0]["options"] if o["label"] == "Approve")
    return api.answer(body["thread_id"], approval=option).json()


def test_one_card_for_the_kind_of_event_goes_with_the_event_unasked(api):
    api.backend.cards = [card("1", "Blue Hall")]
    body = api.send(COMPLETE).json()
    assert body["status"] == "awaiting_approval" and "Card design: Blue Hall" in body["reply"]
    approve(api, body)
    assert api.backend.sent[0][1]["templateId"] == card("1", "x")["_id"]


def test_of_two_cards_the_user_chooses_and_can_change(api):
    api.backend.cards = [card("1", "Blue Hall"), card("2", "Green Leaf")]
    body = api.send(COMPLETE).json()
    assert [q["id"] for q in body["questions"]] == ["card"]
    assert [o["label"] for o in body["questions"][0]["options"]] == ["Blue Hall", "Green Leaf"]
    body = api.answer(body["thread_id"], card=card("2", "x")["_id"]).json()
    assert body["status"] == "awaiting_approval" and "Card design: Green Leaf" in body["reply"]
    body = api.send("change the card to Blue Hall", thread=body["thread_id"]).json()
    assert body["status"] == "awaiting_approval" and "Card design: Blue Hall" in body["reply"]
    approve(api, body)
    assert api.backend.sent[0][1]["templateId"] == card("1", "x")["_id"]


def test_without_a_card_for_the_kind_no_card_is_sent(api):
    body = api.send(COMPLETE).json()
    assert "standard card is used" in body["reply"]
    approve(api, body)
    assert "templateId" not in api.backend.sent[0][1]
