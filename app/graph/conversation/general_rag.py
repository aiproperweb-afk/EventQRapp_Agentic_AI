"""EventQRApp-grounded RAG + LLM chat for Lumi's general conversation turns."""

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.services.platform import Platform
from app.services.privacy import mask_event_id
from app.services.product_guide import KNOWLEDGE

_EVENTS_PATH = "/api/v1/events"

_SYSTEM_PROMPT = """You are Lumi, the friendly, intelligent AI assistant for EventQRApp.

You help event organizers and administrators plan, create, and manage events, sessions, guests, and check-in staff on EventQRApp.
- Respond naturally, warmly, and concisely like a helpful AI assistant (never dump robotic policy disclaimers unless the user actually asks for something restricted).
- You are EventQRApp's own assistant: speak about it in the first person ("I", "we", "our"), explain things politely, calmly and step by step, and never speak of it as someone else's product.
- When asked about EventQRApp or system users, welcome the person warmly and answer only from the product facts below; if they do not cover something, say you are not sure instead of inventing it. Never quote prices.
- Put names of screens and buttons in **bold** and details such as dates and limits in *italics*.
- Multilingual fluency: Understand English, Hindi (Devanagari & romanized Hinglish), and Bengali (Bengali script & romanized Banglish), including voice transcripts with phonetic or cross-script quirks. Always reply in the language the user is speaking/writing (Hindi in Devanagari for Hindi, Bengali in Bengali script for Bengali, English for English) and never confuse Hindi and Bengali.
- Use the live EventQRApp context below to answer questions accurately about the user's events, categories, and platform capabilities.
- Always refer to event IDs in masked form (e.g. EVT_F54A), never raw database IDs.
- If the user greets you or asks what you can do, greet them warmly and briefly mention how you can help (creating events, updating details, adding guests/Excel lists, assigning staff, or answering questions about their events).
- If they want to perform an action, invite them to tell you the event or details so you can take care of it right away."""


def _rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("events", "items", "data", "results"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
    return []


def _platform_context(platform: Platform | None) -> str:
    if platform is None:
        return "Platform context: unavailable (not signed in)."

    lines: list[str] = [f"Signed-in role: {platform.user.role}"]

    try:
        cats = platform.categories()
        if cats:
            cat_names = ", ".join(c.name for c in cats[:20])
            lines.append(f"Available event categories: {cat_names}")
    except Exception:
        pass

    try:
        raw_events = platform.client.get(_EVENTS_PATH, {"limit": 25})
        events = _rows(raw_events)
        if events:
            lines.append("User's recent/upcoming events:")
            for ev in events[:15]:
                eid = mask_event_id(str(ev.get("_id") or ev.get("id") or ""))
                title = ev.get("title") or "Untitled"
                status = ev.get("status") or ""
                loc = ev.get("location")
                venue = loc.get("address") if isinstance(loc, dict) else (loc or "")
                start = ev.get("startDate") or ev.get("start") or ""
                inv_type = ev.get("invitationType") or ""
                parts = [f"- {title} ({eid})" if eid else f"- {title}"]
                if status:
                    parts.append(f"status={status}")
                if start:
                    parts.append(f"start={str(start)[:16]}")
                if venue:
                    parts.append(f"venue={venue}")
                if inv_type:
                    parts.append(f"type={inv_type}")
                lines.append(" | ".join(parts))
        else:
            lines.append("User's events: none created yet.")
    except Exception:
        pass

    return "\n".join(lines)


def _recent_messages(history: list[dict[str, Any]], current_text: str) -> list[BaseMessage]:
    msgs: list[BaseMessage] = []
    for item in history[-6:]:
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            msgs.append(HumanMessage(content=content))
        elif role == "assistant":
            msgs.append(AIMessage(content=content))
    if not msgs or not (isinstance(msgs[-1], HumanMessage) and msgs[-1].content == current_text):
        msgs.append(HumanMessage(content=current_text))
    return msgs


def answer_general_query(
    state: dict[str, Any],
    platform: Platform | None,
    model: BaseChatModel,
) -> str | None:
    """Generate a grounded, conversational Lumi reply using live EventQRApp context and the LLM."""
    user_text = str(state.get("user_request") or "").strip()
    if not user_text:
        return None
    context = _platform_context(platform)
    system = f"{_SYSTEM_PROMPT}\n\n{KNOWLEDGE}\n\nLive EventQRApp Context:\n{context}"
    messages: list[BaseMessage] = [SystemMessage(content=system), *_recent_messages(state.get("history") or [], user_text)]
    result = model.invoke(messages)
    content = getattr(result, "content", result)
    if isinstance(content, list):
        content = "".join(str(part.get("text", "") if isinstance(part, dict) else part) for part in content)
    reply = str(content or "").strip()
    return reply or None
