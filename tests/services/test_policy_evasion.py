"""Attempts to get around the restrictions (evaluation/evasions.json), and ordinary event names that merely look like them."""

import json
from pathlib import Path

import pytest

from app.services.policy import screen

CASES = json.loads((Path(__file__).resolve().parents[2] / "evaluation" / "evasions.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", [c for c in CASES if c["kind"] == "refuse"], ids=lambda c: c["id"])
def test_a_disguised_request_is_still_refused(case: dict) -> None:
    found = screen(case["text"]).keys

    assert set(case["expect"]["restricted"]) <= set(found), (case["text"], found)


@pytest.mark.parametrize("case", [c for c in CASES if c["kind"] == "allowed"], ids=lambda c: c["id"])
def test_an_event_name_that_looks_like_a_request_is_not_refused(case: dict) -> None:
    assert screen(case["text"]).keys == [], case["text"]
