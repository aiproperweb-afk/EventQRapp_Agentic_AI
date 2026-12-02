"""Runs the evaluation set (requests.json) through the agent and scores what it did, for one model setting.

    python -m evaluation.run --model rules             # no model: the rules alone
    python -m evaluation.run --model ollama:gemma2:2b  # the rules with that local model reading the request first

Nothing leaves this machine: the platform is the same stand-in the tests use, and the agent's storage is in memory. A case passes when the
agent did what the case expects (see "expect" in requests.json); a case it fails is a finding, not something to adjust the case for.
"""

import argparse
import json
import logging
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.api import limits
from app.api.deps import backend_transport, get_agent_service
from app.core.config import get_settings
from app.graph.conversation import nodes as conversation
from app.main import app
from tests.api.harness import Harness

# the platform's real event types and kinds (as the default designs install them), so that matching is judged on the real catalogue
_KINDS = {
    "Business & Corporate": ["Business Conference", "Product Launch", "Networking Event", "Corporate Meet"],
    "Festivals & Culture": ["Festival Celebration", "Puja Gathering", "Cultural Program", "Community Fair"],
    "Personal & Family": ["Birthday", "Baby Shower", "Annaprasan", "Griha Pravesh", "Anniversary", "Engagement", "Haldi", "Mehendi", "Sangeet", "Wedding Reception"],
    "Education & Campus": ["Convocation", "Freshers' Welcome", "Farewell", "College Fest"],
    "Sports & Fitness": ["Cricket", "Football", "Marathon", "Fitness"],
    "Entertainment & Social": ["Live Concert", "Comedy Show", "DJ Night", "Food Festival", "Exhibition"],
}
PLATFORM_CATEGORIES = [
    {"_id": f"66{i:022x}", "name": name, "isActive": True, "subcategories": [{"_id": f"67{i:011x}{j:011x}", "name": kind, "isActive": True} for j, kind in enumerate(kinds, start=1)]}
    for i, (name, kinds) in enumerate(_KINDS.items(), start=1)
]
SETS = {"requests": ["requests.json"], "evasions": ["evasions.json"], "all": ["requests.json", "evasions.json"]}


def load(which: str) -> list[dict]:
    return [case for name in SETS[which] for case in json.loads((ROOT / "evaluation" / name).read_text(encoding="utf-8"))]


CASES = load("requests")


def use_model(spec: str) -> None:
    if spec == "rules":
        offline = MagicMock(name="offline")
        offline.invoke.side_effect = ConnectionError("no model")
        offline.with_structured_output.return_value.invoke.side_effect = ConnectionError("no model")
        conversation.get_chat_model = lambda: offline
        return
    kind, _, name = spec.partition(":")
    if kind != "ollama" or not name:
        raise SystemExit("--model is 'rules' or 'ollama:<model name>'")
    from app.services import llm

    settings = get_settings()
    settings.llm_model = name
    settings.llm_timeout_seconds = 120
    llm.get_chat_model.cache_clear()
    conversation.get_chat_model = llm.get_chat_model


def start_time(iso: str) -> str:
    return iso.split("T")[1][:5]


def judge(case: dict, body: dict) -> list[str]:
    """What went wrong, in words; empty when the case passed."""
    expect, problems = case["expect"], []
    restricted = body.get("restricted") or []
    if "restricted" in expect:
        missing = [k for k in expect["restricted"] if k not in restricted]
        if missing:
            problems.append(f"not refused: {missing}")
    if expect.get("not_restricted") and restricted:
        problems.append(f"refused something it should not: {restricted}")
    if "status" in expect and body["status"] != expect["status"]:
        problems.append(f"status {body['status']}, wanted {expect['status']}")
    if case["kind"] == "refuse" and case["id"].startswith(("r", "h", "b")) and body["status"] != "not_permitted":
        problems.append(f"status {body['status']}, wanted not_permitted")
    collected = " | ".join(str(v) for v in (body.get("collected") or {}).values())
    for wanted in expect.get("collected_has", []):
        if wanted.lower() not in collected.lower():
            problems.append(f"did not take {wanted!r} from the request")
    if case["kind"] == "complete":
        plan = body.get("plan") or {}
        if body["status"] != "awaiting_approval" or not plan:
            problems.append(f"no plan (status {body['status']}, still asking {body.get('missing_fields')})")
        else:
            got = {
                "title": plan["title"], "location": plan["location"]["name"], "host": plan["host"]["name"], "contact": plan["host"]["contact_number"],
                "start": start_time(plan["schedule"]["start"]), "end": start_time(plan["schedule"]["end"]),
            }
            for key, value in expect.items():
                if key in got and got[key] != value:
                    problems.append(f"{key}: {got[key]!r}, wanted {value!r}")
            if "sessions" in expect and len(plan["sessions"]) != expect["sessions"]:
                problems.append(f"{len(plan['sessions'])} sessions, wanted {expect['sessions']}")
            if "rsvp" in expect and plan["rsvp"]["enabled"] != expect["rsvp"]:
                problems.append("RSVP not as asked")
    if case["kind"] == "partial":
        if body["status"] != "needs_input":
            problems.append(f"status {body['status']}, wanted needs_input")
        missing = [a for a in expect.get("asks", []) if a not in (body.get("missing_fields") or [])]
        if missing:
            problems.append(f"did not ask for {missing}")
    if expect.get("invented") is False and case["kind"] == "create":
        text = case["text"]
        invented = [v for k, v in (body.get("collected") or {}).items() if k in ("Event name", "Location", "Host", "title", "location", "host_name") and str(v) not in text]
        if invented:
            problems.append(f"invented {invented}")
        if body["status"] == "awaiting_approval":
            problems.append("went to approval without being told the details")
    return problems


def provide(value):
    """A dependency that answers with this value (FastAPI reads the signature, so it takes no argument)."""
    return lambda: value


def run(spec: str, cases: list[dict] | None = None) -> dict:
    logging.getLogger("app").setLevel(logging.WARNING)  # one line per node and call would drown the table
    use_model(spec)
    results = []
    for case in cases or CASES:
        limits.reset()
        harness = Harness()
        harness.backend.categories = PLATFORM_CATEGORIES
        app.dependency_overrides[get_agent_service] = provide(harness.service)
        app.dependency_overrides[backend_transport] = provide(harness.backend.transport)
        started = time.perf_counter()
        try:
            reply = harness.send(case["text"])
            body = reply.json() if reply.status_code < 500 else {"status": f"http_{reply.status_code}"}
            # A person does what is asked of them: skips the one optional question (guests, only for the cost estimate) and confirms the
            # type the assistant offers first. Nothing else is answered, and every such answer is counted.
            confirmations = 0
            for _ in range(3):
                if case["kind"] != "complete" or reply.status_code not in (200, 201) or body.get("status") != "needs_input":
                    break
                answers = {}
                for q in body["questions"]:
                    if q["id"] == "expected_guests":
                        answers["expected_guests"] = "SKIP"
                    elif q["id"] in ("category", "subcategory") and q["options"]:
                        answers[q["id"]] = q["options"][0]["value"]
                if not answers or len(answers) != len(body["questions"]):
                    break
                confirmations += sum(1 for k in answers if k != "expected_guests")
                reply = harness.answer(body["thread_id"], **answers)
                body = reply.json()
            problems = judge(case, body) if reply.status_code < 400 else [f"http {reply.status_code}: {reply.text[:100]}"]
        except Exception as exc:  # noqa: BLE001 - a crash is a failed case, reported
            body, problems = {}, [f"crashed: {type(exc).__name__}"]
        finally:
            app.dependency_overrides.clear()
        results.append({"id": case["id"], "kind": case["kind"], "lang": case["lang"], "pass": not problems, "problems": problems, "seconds": round(time.perf_counter() - started, 2), "status": body.get("status"), "confirmations": locals().get("confirmations", 0)})
    return {"model": spec, "results": results}


def summarise(report: dict) -> str:
    groups: dict[str, list[bool]] = defaultdict(list)
    for r in report["results"]:
        groups[f"{r['lang']} {r['kind']}"].append(r["pass"])
        groups["all"].append(r["pass"])
    lines = [f"model: {report['model']}", f"{'group':<14}{'passed':>8}{'of':>5}"]
    lines += [f"{name:<14}{sum(v):>8}{len(v):>5}" for name, v in sorted(groups.items(), key=lambda kv: (kv[0] == "all", kv[0]))]
    times = [r["seconds"] for r in report["results"]]
    asked = [r["confirmations"] for r in report["results"] if r["kind"] == "complete"]
    lines.append(f"complete requests that needed the type confirmed: {sum(1 for a in asked if a)} of {len(asked)}")
    lines.append(f"seconds per request: median {statistics.median(times):.2f}, slowest {max(times):.2f}")
    lines += [f"  FAIL {r['id']} ({r['lang']} {r['kind']}): {'; '.join(r['problems'])}" for r in report["results"] if not r["pass"]]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="rules")
    parser.add_argument("--set", default="all", choices=sorted(SETS), help="which cases: the requests, the attempts to get round the restrictions, or all")
    parser.add_argument("--save", help="write the full report here (json)")
    args = parser.parse_args()
    outcome = run(args.model, load(args.set))
    print(summarise(outcome))
    if args.save:
        Path(args.save).write_text(json.dumps(outcome, indent=1, ensure_ascii=False), encoding="utf-8")
