"""Shared by the notebooks: draw the real compiled graphs (offline), and run them without any external service."""

import itertools
import sys
from html import escape
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from IPython.display import HTML, SVG, display

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_CHATS = itertools.count(1)

NOTEBOOKS = (
    ("root_workflow_alignment.ipynb", "Overview: whole workflow and phase status"),
    ("event_agent_workflow.ipynb", "End to end: request, clarification, plan"),
    ("phase3_persistence.ipynb", "Phase 3: checkpoints, resume, locks"),
    ("phase4_conversation.ipynb", "Phase 4: conversation subgraph"),
    ("phase5_planning.ipynb", "Phase 5: planning subgraph"),
    ("phase6_connect.ipynb", "Phase 6: sign-in, platform reads and restrictions"),
    ("phase7_validation.ipynb", "Phase 7: validation and suggested sessions"),
    ("phase8_review.ipynb", "Phase 8: plan approval"),
    ("phase9_write_tools.ipynb", "Phase 9: write tools"),
    ("phase10_execution.ipynb", "Phase 10: execution and verification"),
    ("phase11_12_clients_and_hardening.ipynb", "Phases 11 and 12: chat clients and hardening"),
    ("tasks_on_events.ipynb", "Tasks on existing events: edit, cancel, delete, guests, staff"),
)


# ----------------------------------------------------------------------------------------------------------------
# Models and services
# ----------------------------------------------------------------------------------------------------------------
def use_model(real: bool = False) -> None:
    """By default the model is switched off, so the rules answer and every run gives the same output.

    `use_model(True)` uses the configured Ollama model (slower, and its wording changes from run to run).
    """
    from app.graph.conversation import nodes as conversation
    from app.services.llm import get_chat_model

    if real:
        conversation.get_chat_model = get_chat_model
        print("Model: the configured Ollama model")
        return
    offline = MagicMock(name="offline-model")
    offline.with_structured_output.return_value.invoke.side_effect = ConnectionError("model switched off")
    conversation.get_chat_model = lambda: offline
    print("Model: switched off (rule-based path). Call use_model(True) to use Ollama.")


def memory_service(checkpointer: Any = None, like: Any = None) -> Any:
    """The real AgentService and root graph, with everything kept in memory (no MongoDB needed).

    `like` is an earlier service whose stored threads, messages and runs are shared, as after a restart.
    """
    from langgraph.checkpoint.memory import MemorySaver

    from app.graph.graph import build_agent_graph
    from app.persistence.approval_repository import ApprovalRepository
    from app.persistence.message_repository import MessageRepository
    from app.persistence.run_repository import RunRepository
    from app.persistence.thread_repository import ThreadRepository
    from app.persistence.write_repository import WriteRepository
    from app.services.agent_service import AgentService
    from app.services.approval_service import ApprovalService
    from app.services.thread_service import ThreadService
    from tests.persistence.fakes import FakeCollection

    return AgentService(
        graph=build_agent_graph(checkpointer=checkpointer or MemorySaver()),
        thread_service=like.thread_service if like else ThreadService(ThreadRepository(FakeCollection())),
        message_repository=like.message_repository if like else MessageRepository(FakeCollection()),
        run_repository=like.run_repository if like else RunRepository(FakeCollection(), FakeCollection()),
        approval_service=like.approvals if like else ApprovalService(ApprovalRepository(FakeCollection())),
        write_repository=like.writes if like else WriteRepository(FakeCollection()),
    )


def sample_platform(who: str = "organizer", organizer_id: str | None = None, backend: Any = None) -> tuple[Any, Any]:
    """(a signed-in platform, the stand-in backend answering it). The stand-in is the one the tests use: nothing leaves this machine, and
    what an approved plan creates exists only in it.

    `who` is "organizer", "other" or "admin"; an administrator may pass the chosen organizer's id.
    """
    from app.services.platform import BackendPlatform
    from app.tools.custom.backend import BackendClient
    from app.tools.custom.user import get_current_user
    from tests.fake_backend import FakeBackend

    if backend is None:
        backend = FakeBackend()
        backend.accepts_writes = True
    client = BackendClient(f"{who}-token", base_url="http://backend.sample", transport=backend.transport)
    return BackendPlatform(client, get_current_user(client), organizer_id), backend


def turn(service: Any, thread_id: str, text: str = "", platform: Any = None, **answers: str) -> dict[str, Any]:
    """Send a message, or answers to the pending questions (by question id), and print what the agent did."""
    from app.services.agent_replies import build_reply

    user_id = platform.user.user_id if platform else "notebook-user"
    result = service.invoke({"thread_id": thread_id, "user_id": user_id, "user_request": text}, platform=platform, answers=answers or None)
    if text:
        print(f"you    > {text}")
    for name, value in answers.items():
        print(f"you    > [{name}] {value}")
    print(f"status > {result.get('status')}   intent: {result.get('intent')}")
    reply = build_reply(thread_id, result)
    if reply.status == "needs_input":
        show_questions(reply)
    else:
        # (a plan waiting for a decision is shown by its summary, which ends with the question)
        print("agent  > " + reply.reply.replace("\n", "\n         "))
    if reply.status == "approved":
        show_plan(result["event_plan"])
    print()
    return result


def option(result: dict[str, Any], label: str) -> str:
    """The value of the option shown with this label: what a button sends."""
    questions = result["__interrupt__"][0].value["questions"]
    return next(o["value"] for q in questions for o in q["options"] if o["label"] == label)


def show_questions(reply: Any) -> None:
    """What a chat screen would show: any notice, what is known, and the questions with their options."""
    notice = reply.reply.split("To continue with your event:")[0] if reply.restricted else ""
    if notice:
        print("agent  > " + notice.strip().replace("\n", "\n         "))
    if reply.collected:
        print("agent  > So far I have: " + "; ".join(f"{k}: {v}" for k, v in reply.collected.items()))
    table(["Question id", "Question", "Options to pick", "May type?"], [
        [q.id, q.text, " | ".join(f"{o.label}  [{o.value}]" if o.label != o.value else o.label for o in q.options) or "-", "yes" if q.allow_custom else "options"]
        for q in reply.questions
    ])
    if len(reply.missing_fields) > len(reply.questions):
        print(f"still to come: {', '.join(m for m in reply.missing_fields if m not in [q.id for q in reply.questions])}")


def chat(service: Any = None, platform: Any = None, ask: Any = input) -> dict[str, Any]:
    """Try it yourself: describe the event, then pick an option by its number or type an answer. An empty first line ends it."""
    from app.services.agent_replies import build_reply

    service = service or memory_service()
    platform = platform or sample_platform()[0]
    thread = f"chat-{next(_CHATS)}"
    user = platform.user.user_id
    message = ask("Describe the event you want to create: ").strip()
    result: dict[str, Any] = {}
    answers: dict[str, str] = {}
    while message or answers:
        result = service.invoke({"thread_id": thread, "user_id": user, "user_request": message}, platform=platform, answers=answers or None)
        reply = build_reply(thread, result)
        # a plan to decide on, or a creation waiting for "Try again" or "Stop here"
        deciding = reply.status in ("awaiting_approval", "execution_paused") and bool(reply.questions)
        if reply.status != "needs_input" and not deciding:
            print("\n" + reply.reply)
            if reply.plan:
                show_plan(reply.plan)
            break
        if deciding:
            print("\n" + reply.reply)
        elif reply.restricted:
            print("\n" + reply.reply.split("To continue with your event:")[0].strip())
        if reply.collected:
            print("\nSo far I have: " + "; ".join(f"{k}: {v}" for k, v in reply.collected.items()))
        message, answers = "", {}
        for question in reply.questions:
            print(f"\n{question.text}")
            for number, option in enumerate(question.options, start=1):
                print(f"  {number}) {option.label}")
            typed = ask("Pick a number or type your answer (Enter to leave it for later): " if question.options else "Your answer: ").strip()
            if typed.isdigit() and question.type != "number" and 1 <= int(typed) <= len(question.options):
                typed = question.options[int(typed) - 1].value
            if typed:
                answers[question.id] = typed
        if not answers:
            message = ask("Type a message, or press Enter to stop: ").strip()
    return result


def table(headers: list[str], rows: list[list[Any]]) -> None:
    head = "".join(f"<th style='text-align:left'>{escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td style='text-align:left'>{escape(str(c))}</td>" for c in row) + "</tr>" for row in rows)
    display(HTML(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"))


def show_plan(plan: dict[str, Any]) -> None:
    """The plan with where every value came from: the user's answer or the platform."""
    sources = plan["provenance"]
    schedule, bill, rsvp = plan["schedule"], plan["billing"], plan["rsvp"]
    rows = [
        ["Title", plan["title"], sources["title"]],
        ["Category", " > ".join(filter(None, (plan["category"]["name"], plan["category"]["subcategory"]))) + f" ({plan['category']['status']})", sources["category"]],
        *([["Organizer", plan["organizer"]["name"] or plan["organizer"]["organizer_id"], "from the sign-in or the administrator's choice"]] if plan.get("organizer") else []),
        ["Location", plan["location"]["name"], sources["location"]],
        ["Host", f"{plan['host']['name']}, {plan['host']['contact_number']}", f"{sources['host_name']}, number: {sources['contact_number']}"],
        ["Starts", schedule["start"], f"date: {sources['date']}, time: {sources['start_time']}"],
        ["Ends", schedule["end"], f"time: {sources['end_time']}"],
        ["Time zone", schedule["time_zone"], sources["time_zone"]],
        ["Invitations", plan["invitation_type"], sources["invitation_type"]],
        ["RSVP", f"until {rsvp['last_date']}" if rsvp["enabled"] else "off", sources["rsvp"]],
        ["Food preference", ", ".join(plan["food_preference"]["options"]) or "not asked", sources["food_preference"]],
        ["Description", plan["description"] or "(none)", sources.get("description", "-")],
    ]
    rows += [["Session", f"{s['title']}: {s['start']} to {s['end']}", sources["sessions"]] for s in plan["sessions"]]
    price = f"₹{bill['rate_per_invitee']} per guest + {bill['gst_percent']}% GST"
    rows.append(["Price (set by the administrator)", price, f"rate: {bill['rate_source']}, GST: {bill['gst_source']}"])
    if bill["expected_guests"]:
        rows.append(["Estimated cost", f"{bill['expected_guests']} guests on WhatsApp or printed cards (email is free): ₹{bill['subtotal']} + ₹{bill['gst']} GST = ₹{bill['total']}", sources["expected_guests"]])
    table(["Value", "Planned", "Source"], rows)
    table(["Before you create it"], [[note] for note in plan["notes"]])


# ----------------------------------------------------------------------------------------------------------------
# Graph drawing (local SVG: nothing is sent to an online diagram service)
# ----------------------------------------------------------------------------------------------------------------
def _layout(nodes: list[str], edges: list[Any]) -> tuple[dict[str, int], set[tuple[str, str]]]:
    """A layer per node (longest path from the start); edges that loop back are set aside."""
    out: dict[str, list[str]] = {n: [] for n in nodes}
    for edge in edges:
        out[edge.source].append(edge.target)
    back: set[tuple[str, str]] = set()
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(node: str) -> None:
        state[node] = 1
        for target in out[node]:
            if state.get(target) == 1:
                back.add((node, target))
            elif target not in state:
                visit(target)
        state[node] = 2
        order.append(node)

    for node in ["__start__", *nodes]:
        if node in out and node not in state:
            visit(node)
    layer = {n: 0 for n in nodes}
    for node in reversed(order):
        for target in out[node]:
            if (node, target) not in back:
                layer[target] = max(layer[target], layer[node] + 1)
    for end in [n for n in nodes if n == "__end__"]:
        layer[end] = max(layer.values())
    return layer, back


def graph_svg(graph: Any, xray: bool = False) -> str:
    """Layered drawing in which a route that skips layers gets its own lane, so no arrow hides behind a box."""
    view = graph.get_graph(xray=1 if xray else 0)
    nodes, edges = list(view.nodes), view.edges
    layer, back = _layout(nodes, edges)
    labels = {n: {"__start__": "START", "__end__": "END"}.get(n.split(":")[-1], n.split(":")[-1]) for n in nodes}
    width = {n: max(90, len(labels[n]) * 7 + 26) for n in nodes}
    height, gap_x, gap_y = 34, 30, 52

    # each edge as a chain of points from the upper node to the lower one, with a placeholder in every layer between
    chains: list[tuple[list[str], bool, bool]] = []  # (chain, conditional, loops back)
    for number, edge in enumerate(edges):
        looping = (edge.source, edge.target) in back
        upper, lower = (edge.target, edge.source) if looping else (edge.source, edge.target)
        chain = [upper]
        for level in range(layer[upper] + 1, layer[lower]):
            owner = upper.split(":")[0] if ":" in upper and upper.split(":")[0] == lower.split(":")[0] else ""
            lane = f"{owner}:~{number}-{level}" if owner else f"~{number}-{level}"
            layer[lane], width[lane] = level, 14
            chain.append(lane)
        chains.append(([*chain, lower], edge.conditional, looping))

    rows: dict[int, list[str]] = {}
    for node in layer:
        rows.setdefault(layer[node], []).append(node)
    above: dict[str, list[str]] = {n: [] for n in layer}
    below: dict[str, list[str]] = {n: [] for n in layer}
    for chain, _, _ in chains:
        for upper, lower in itertools.pairwise(chain):
            below[upper].append(lower)
            above[lower].append(upper)
    place = {n: i for row in rows.values() for i, n in enumerate(row)}
    for sweep in range(6):  # order each layer by the average position of its neighbours, to reduce crossings
        near = above if sweep % 2 == 0 else below
        for level in sorted(rows, reverse=sweep % 2 == 1):
            rows[level].sort(key=lambda n: sum(place[m] - len(rows[layer[m]]) / 2 for m in near[n]) / len(near[n]) if near[n] else 0)
            place.update({n: i for i, n in enumerate(rows[level])})

    canvas = max(sum(width[n] for n in row) + gap_x * (len(row) - 1) for row in rows.values()) + 120
    x: dict[str, float] = {}
    for row in rows.values():
        left = (canvas - sum(width[n] for n in row) - gap_x * (len(row) - 1)) / 2
        for node in row:
            x[node] = left + width[node] / 2
            left += width[node] + gap_x
    y = {n: 30 + layer[n] * (height + gap_y) for n in layer}
    total_height = max(y.values()) + height + 30

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{canvas:.0f}" height="{total_height:.0f}" font-family="sans-serif" font-size="12">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<defs><marker id="head" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#4A5470"/></marker></defs>',
    ]
    for prefix in dict.fromkeys(n.split(":")[0] for n in nodes if ":" in n):
        inside = [n for n in layer if n.startswith(f"{prefix}:")]
        left = min(x[n] - width[n] / 2 for n in inside) - 16
        right = max(x[n] + width[n] / 2 for n in inside) + 16
        top = min(y[n] for n in inside) - 24
        bottom = max(y[n] for n in inside) + height + 10
        parts.append(f'<rect x="{left:.0f}" y="{top}" width="{right - left:.0f}" height="{bottom - top}" rx="12" fill="#F0F4FF" stroke="#B9CBF5"/>')
        parts.append(f'<text x="{left + 10:.0f}" y="{top + 13}" fill="#1F65FF" font-weight="bold">{escape(prefix)} subgraph</text>')
    for chain, conditional, looping in chains:
        path = f"M{x[chain[0]]:.0f} {y[chain[0]] + height}"
        previous = (x[chain[0]], y[chain[0]] + height)
        for index, point in enumerate(chain[1:], start=1):
            end = (x[point], y[point])
            path += f" C{previous[0]:.0f} {previous[1] + gap_y * 0.6:.0f} {end[0]:.0f} {end[1] - gap_y * 0.6:.0f} {end[0]:.0f} {end[1]}"
            previous = end
            if index < len(chain) - 1:  # straight through the placeholder's layer
                path += f" L{end[0]:.0f} {end[1] + height}"
                previous = (end[0], end[1] + height)
        dash = ' stroke-dasharray="5 4"' if conditional else ""
        arrow = 'marker-start="url(#head)"' if looping else 'marker-end="url(#head)"'
        colour = "#C2410C" if looping else "#4A5470"
        parts.append(f'<path d="{path}" fill="none" stroke="{colour}" stroke-width="1.2"{dash} {arrow}/>')
    for node in nodes:
        terminal = labels[node] in ("START", "END")
        parts.append(
            f'<rect x="{x[node] - width[node] / 2:.0f}" y="{y[node]}" width="{width[node]}" height="{height}" rx="{17 if terminal else 7}" '
            f'fill="{"#000B2C" if terminal else "#ffffff"}" stroke="{"#000B2C" if terminal else "#1F65FF"}" stroke-width="1.4"/>'
        )
        parts.append(
            f'<text x="{x[node]:.0f}" y="{y[node] + 21}" text-anchor="middle" fill="{"#ffffff" if terminal else "#000B2C"}">{escape(labels[node])}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def show_graph(graph: Any, xray: bool = False) -> None:
    """Draw a compiled graph. Dashed arrows are conditional routes, orange ones loop back; `xray` opens the subgraphs."""
    view = graph.get_graph(xray=1 if xray else 0)
    print(f"{len(view.nodes)} nodes, {len(view.edges)} edges (dashed = conditional route, orange = loops back)")
    display(SVG(graph_svg(graph, xray)))


def links(current: str) -> str:
    """Markdown links between the notebooks."""
    return " · ".join(f"**{title}**" if name == current else f"[{title}]({name})" for name, title in NOTEBOOKS)


if __name__ == "__main__":
    # a conversation in the terminal, against the stand-in backend: python notebooks/notebook_support.py [--model]
    use_model("--model" in sys.argv)

    def table(headers: list[str], rows: list[list[Any]]) -> None:
        for row in rows:
            print("  " + " | ".join(str(cell) for cell in row))

    try:
        chat()
    except (KeyboardInterrupt, EOFError):
        print()
