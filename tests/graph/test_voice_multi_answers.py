"""Tests for multi-field voice/spoken answer matching against pending questions."""

from app.graph.conversation.nodes import apply_answers


def _pending_fixture():
    return [
        {
            "id": "category",
            "header": "Type",
            "type": "choice",
            "text": "What type of event is it?",
            "options": [
                {"value": "Business & Corporate", "label": "Business & Corporate"},
                {"value": "Education & Campus", "label": "Education & Campus"},
            ],
        },
        {
            "id": "end_time",
            "header": "End time",
            "type": "time",
            "text": "What time does it end?",
            "options": [{"value": "23:00", "label": "11:00 PM"}],
        },
        {
            "id": "expected_guests",
            "header": "Guests",
            "type": "number",
            "text": "About how many guests do you expect?",
            "options": [{"value": "SKIP", "label": "Skip"}],
        },
        {
            "id": "description",
            "header": "Description",
            "type": "text",
            "text": "How should the event be described?",
            "options": [
                {"value": "SUGGEST", "label": "Suggest one for me"},
                {"value": "NONE", "label": "No description"},
            ],
        },
    ]


def test_spoken_multi_field_reply_fills_all_pending_questions():
    state = {
        "pending_questions": _pending_fixture(),
        "requirements": {},
        "candidates": {},
        "answers": {},
        "user_request": "the event category is business and corporate, the end time is 9 p.m., skip guests and suggest one for me",
    }
    out = apply_answers(state)
    req = out["requirements"]
    assert req["category"] == "Business & Corporate"
    assert req["end_time"] == "21:00"
    assert req["expected_guests_skipped"] is True
    assert req["description_choice"] == "SUGGEST"
    assert out["pending_questions"] == []


def test_spoken_partial_reply_fills_matched_and_keeps_rest():
    state = {
        "pending_questions": _pending_fixture(),
        "requirements": {},
        "candidates": {},
        "answers": {},
        "user_request": "business and corporate, end time is 9 p.m.",
    }
    out = apply_answers(state)
    req = out["requirements"]
    assert req["category"] == "Business & Corporate"
    assert req["end_time"] == "21:00"
    remaining_ids = [q["id"] for q in out["pending_questions"]]
    assert remaining_ids == ["expected_guests", "description"]


def test_naturalized_english_hindi_and_bengali_answers():
    for text in (
        "make it business and corporate, end at nine in the evening, skip guests and suggest a description",
        "बिज़नेस एंड कॉर्पोरेट, शाम ९ बजे खत्म, मेहमान छोड़ दो, डिस्क्रिप्शन सजेस्ट कर दो",
        "বিজনেস অ্যান্ড কর্পোরেট, রাত ৯টায় শেষ, গেস্ট স্কিপ করো, ডেসক্রিপশন সাজেস্ট করো",
    ):
        state = {
            "pending_questions": _pending_fixture(),
            "requirements": {},
            "candidates": {},
            "answers": {},
            "user_request": text,
        }
        out = apply_answers(state)
        req = out["requirements"]
        assert req["category"] == "Business & Corporate"
        assert req["end_time"] == "21:00"
        assert req["expected_guests_skipped"] is True
        assert req["description_choice"] == "SUGGEST"
        assert out["pending_questions"] == []
