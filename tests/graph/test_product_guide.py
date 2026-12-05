from app.graph.conversation.nodes import (
    check_policy,
    detect_intent,
    handle_general_query,
)
from app.services.product_guide import PRODUCT_TOUR, STAFF_TOUR, about, written_answer


def asked(text: str) -> dict:
    return {"user_request": text, "messages": [{"role": "user", "content": text}], "history": []}


def test_questions_about_the_product_get_the_written_tour() -> None:
    for text in ("What is EventQRapp?", "Tell me about eventqrapp", "How does your app work?", "Explain the product flow"):
        assert written_answer(text) == PRODUCT_TOUR, text
    for text in ("How does a system user check in guests?", "Explain the system user flow", "What do system users do?"):
        assert written_answer(text) == STAFF_TOUR, text


def test_requests_to_act_and_other_questions_are_left_alone() -> None:
    for text in ("Add a system user", "Can you assign system users to Soil Summit", "Check in these guests", "Create an event", "Hello", "How is my event doing?"):
        assert about(text) is None, text


def test_a_particular_question_or_another_language_is_left_to_the_model() -> None:
    assert about("How do I add guests in this app?") == "product" and written_answer("How do I add guests in this app?") is None
    assert about("EventQRapp क्या है?") == "product" and written_answer("EventQRapp क्या है?") is None


def test_the_tour_can_be_read_aloud_and_names_no_price() -> None:
    for tour in (PRODUCT_TOUR, STAFF_TOUR):
        assert len(tour) <= 2500
        assert "\n\n1." not in tour  # the website cuts a stored reply there
        assert not any(word in tour.lower() for word in ("free", "₹", "rupee"))


def test_asking_how_system_users_scan_is_answered_not_refused() -> None:
    state = asked("How does a system user check in guests?")
    assert check_policy(state)["restricted"] == []
    assert detect_intent(state)["intent"] == "GENERAL_QUERY"
    reply = handle_general_query(state)
    assert reply["status"] == "general_query_handled" and reply["general_reply"] == STAFF_TOUR


def test_a_payment_question_about_the_product_is_still_refused() -> None:
    state = asked("How do I pay in this app?")
    assert "payments" in check_policy(state)["restricted"]
