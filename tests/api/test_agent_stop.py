"""'Stop' ends an event that is being made, at the questions and at the plan; it is never read as a detail of the event."""

import pytest

from tests.api.harness import COMPLETE, Harness


@pytest.mark.parametrize("text", ["stop", "Stop.", "never mind", "forget it", "please stop creating the event"])
def test_stop_at_the_questions_ends_it(api: Harness, text: str) -> None:
    first = api.send("I want to create a wedding reception").json()
    assert first["status"] == "needs_input"

    done = api.send(text, thread=first["thread_id"]).json()

    assert done["status"] == "task_done" and done["questions"] == []
    assert "Stopped. Nothing was created." in done["reply"]
    # the next message starts afresh
    again = api.send("I want to create a wedding reception", thread=first["thread_id"]).json()
    assert again["status"] == "needs_input" and "title" in again["missing_fields"]


def test_stop_at_the_plan_discards_it(api: Harness) -> None:
    plan = api.send(COMPLETE).json()

    done = api.send("stop", thread=plan["thread_id"]).json()

    assert done["status"] == "rejected" and "nothing was created" in done["reply"]
    assert api.backend.changed == []


def test_words_that_only_hold_stop_are_not_a_stop(api: Harness) -> None:
    first = api.send("I want to create a wedding reception").json()

    done = api.send("The title is Stop Plastic Summit", thread=first["thread_id"]).json()

    assert done["status"] == "needs_input" and "Stopped" not in done["reply"]
