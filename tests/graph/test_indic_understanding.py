"""Tests for Hindi and Bengali understanding, normalization, and intent fallback."""

from app.graph.conversation.grounding import read_by_rules
from app.graph.conversation.nodes import _classify_intent_heuristic
from app.schemas.requirements import IntentCategory
from app.utils.indic import has_indic, normalize_indic


def test_indic_detection_and_normalization():
    bn = "কলকাতায় ২৫ ডিসেম্বর ২০২৬ সকাল ১০টা থেকে বিকাল ৫টা পর্যন্ত বিজনেস কনফারেন্স"
    assert has_indic(bn)
    norm_bn = normalize_indic(bn)
    assert "Kolkata" in norm_bn
    assert "25 December 2026" in norm_bn
    assert "10 am" in norm_bn
    assert "5 pm" in norm_bn

    req_bn = read_by_rules(norm_bn)
    assert req_bn.location == "Kolkata"
    assert req_bn.date == "25 December 2026"
    assert req_bn.start_time == "10:00"
    assert req_bn.end_time == "17:00"
    assert req_bn.category in ("Conference", "Business")

    hi = "कोलकाता में २५ दिसंबर २०२६ को सुबह १० बजे से शाम ५ बजे तक डिजिटल निमंत्रण बिज़नेस कॉन्फ़्रेंस"
    assert has_indic(hi)
    req_hi = read_by_rules(normalize_indic(hi))
    assert req_hi.location == "Kolkata"
    assert req_hi.date == "25 December 2026"
    assert req_hi.start_time == "10:00"
    assert req_hi.end_time == "17:00"
    assert req_hi.category in ("Conference", "Business")


def test_indic_intent_heuristics():
    assert _classify_intent_heuristic("একটা নতুন ইভেন্ট বানাতে চাই") == IntentCategory.CREATE_EVENT
    assert _classify_intent_heuristic("एक नया इवेंट बनाना है") == IntentCategory.CREATE_EVENT
    assert _classify_intent_heuristic("ami ekta conference korte chai") == IntentCategory.CREATE_EVENT
    assert _classify_intent_heuristic("ইভেন্টের তারিখ বদলাও") == IntentCategory.UPDATE_EVENT
    assert _classify_intent_heuristic("इवेंट रद्द करो") == IntentCategory.UPDATE_EVENT
    assert _classify_intent_heuristic("সেশন যোগ করো") == IntentCategory.MANAGE_SESSIONS
