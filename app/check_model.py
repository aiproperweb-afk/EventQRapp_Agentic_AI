"""One short call to the configured model: ``python -m app.check_model``.

The assistant carries on with its rules when a model call fails, so a wrong key or model name does not show in the chat. This says so.
It sends one fixed sentence and never prints the key.
"""

import sys

from app.core.config import get_settings
from app.services.llm import get_chat_model


def main() -> int:
    settings = get_settings()
    print(f"provider: {settings.llm_provider}  model: {settings.llm_model}")
    try:
        answer = get_chat_model().invoke("Reply with the single word OK.")
    except Exception as error:  # noqa: BLE001 - whatever failed, it is reported
        text = str(error)
        key = settings.production_llm_api_key
        if key and key.get_secret_value():
            text = text.replace(key.get_secret_value(), "[key]")
        print(f"FAILED: {type(error).__name__}: {text[:400]}")
        return 1
    print(f"OK: the model answered {str(answer.content).strip()[:80]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
