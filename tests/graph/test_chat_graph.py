
from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage

from app.graph.conversation.graph import build_chat_graph


def test_chat_graph_returns_model_response() -> None:
    fake_model = MagicMock()
    fake_model.invoke.return_value = AIMessage(
        content="Hello from the test model."
    )

    with patch(
        "app.graph.conversation.nodes.get_chat_model",
        return_value=fake_model,
    ):
        graph = build_chat_graph()
        result = graph.invoke({"message": "Hello"})

    assert result["response"] == "Hello from the test model."
    fake_model.invoke.assert_called_once()


def test_chat_graph_passes_user_message_to_model() -> None:
    fake_model = MagicMock()
    fake_model.invoke.return_value = AIMessage(content="Test response")

    with patch(
        "app.graph.conversation.nodes.get_chat_model",
        return_value=fake_model,
    ):
        graph = build_chat_graph()
        graph.invoke({"message": "Create a technology conference"})

    sent_messages = fake_model.invoke.call_args.args[0]
    assert sent_messages[0].content == "Create a technology conference"
