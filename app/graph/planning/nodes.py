"""Planning subgraph nodes: the user's answers become one typed EventPlan.

The details are checked first (validation.py); anything the user can put right goes back to the conversation as a question. The plan is built by code from what the user gave or chose, and from what the platform sets (time zone, administrator's switches and
price). Nothing else is filled in: a detail without an answer stops planning.
"""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.core.config import get_settings
from app.graph.planning.validation import STILL_NEEDED, check_requirements
from app.graph.state import EventAgentState
from app.schemas.plan import (
    EventPlan,
    PlanningError,
    Source,
    event_window,
    session_window,
)
from app.schemas.requirements import EventRequirements
from app.services.billing_rates import (
    BillingRates,
    default_rates,
    most_per_guest,
    price_for,
    price_line,
)
from app.services.platform import current_platform
from app.utils.dates import resolve_dates

# how many times planning may hand the details back in one run before it gives up
MAX_CORRECTIONS = 3


def _failure(error: PlanningError, node: str) -> dict[str, Any]:
    return {"planning_error": error.model_dump(), "event_plan": None, "node_trace": [node]}


def _now() -> datetime:
    return datetime.now(ZoneInfo(get_settings().default_time_zone))


def receive_requirements(state: EventAgentState) -> dict[str, Any]:
    """Take the requirements; data that is not an event's requirements at all cannot be put right by asking."""
    try:
        EventRequirements.model_validate(state.get("requirements") or {})
    except ValidationError as exc:
        return _failure(PlanningError(code="INVALID_REQUIREMENTS", message="The requirements are not valid.", details=[e["msg"] for e in exc.errors()]), "receive_requirements")
    return {"status": "planning", "planning_error": None, "validation": {}, "node_trace": ["receive_requirements"]}


def read_platform(state: EventAgentState) -> dict[str, Any]:
    """What the administrator has set for this event's organizer: the switches and the price."""
    platform = current_platform()
    organizer_id = (state.get("requirements") or {}).get("organizer_id")
    features = platform.features()
    rates = platform.price(organizer_id)
    return {
        "platform": {
            "rsvp_enabled": features.rsvp, "food_enabled": features.food_preference, "features_known": features.known,
            "rate_per_invitee": str(rates.rate_per_invitee), "gst_percent": str(rates.gst_percent),
            "rate_source": rates.rate_source, "gst_source": rates.gst_source,
            "channel_rates": {key: str(price) for key, price in rates.channels},
        },
        "node_trace": ["read_platform"],
    }


def validate_requirements(state: EventAgentState) -> dict[str, Any]:
    """Check every rule once more on the final details; what is wrong goes back to be asked, a limited number of times."""
    problems = check_requirements(state.get("requirements") or {}, current_platform(), _now())
    if not problems:
        return {"node_trace": ["validate_requirements"]}
    rounds = state.get("corrections") or 0
    if rounds >= MAX_CORRECTIONS:
        missing = all(reason == STILL_NEEDED for reason in problems.values())
        message = f"Planning needs: {', '.join(problems)}." if missing else " ".join(problems.values())
        code = "MISSING_REQUIREMENTS" if missing else "INVALID_REQUIREMENTS"
        return _failure(PlanningError(code=code, message=message, fields=list(problems), details=list(problems.values())), "validate_requirements")
    return {
        "status": "needs_correction", "corrections": rounds + 1, "validation": {"reopen": True, "problems": problems},
        "event_plan": None, "node_trace": ["validate_requirements"],
    }


def _rates(snapshot: dict[str, Any]) -> BillingRates:
    if "rate_per_invitee" not in snapshot:
        return default_rates()
    return BillingRates(
        Decimal(snapshot["rate_per_invitee"]), Decimal(snapshot["gst_percent"]), snapshot["rate_source"], snapshot["gst_source"],
        tuple((key, Decimal(price)) for key, price in (snapshot.get("channel_rates") or {}).items()),
    )


def _billing(req: EventRequirements, rates: BillingRates, notes: list[str]) -> dict[str, Any]:
    most = most_per_guest(rates, req.invitation_type or "DIGITAL")
    prices = dict(rates.channels)
    if prices:
        price = f"per guest: {price_line(prices)}, plus {rates.gst_percent}% GST"
    else:
        price = f"₹{most} per guest + {rates.gst_percent}% GST"
    estimate: dict[str, Any] = {
        "rate_per_invitee": most, "gst_percent": rates.gst_percent,
        "rate_source": rates.rate_source, "gst_source": rates.gst_source,
    }
    if prices:
        estimate["channel_rates"] = prices
    if req.expected_guests:
        subtotal, gst, total = price_for(req.expected_guests, replace(rates, rate_per_invitee=most))
        estimate.update(expected_guests=req.expected_guests, subtotal=subtotal, gst=gst, total=total)
        notes.append(f"Estimated cost for {req.expected_guests} guests{', at most' if prices else ''}: ₹{total} ({price}).")
    unsure = ""
    if rates.rate_source == "assumed_default":
        unsure = " The rate shown is the platform's usual one: your own rate, set by the administrator, could not be read."
    if rates.gst_source == "assumed_default":
        unsure += " The GST shown is the usual rate and could not be confirmed."
    notes.append(f"Creating the event is not charged. Invitations and printed cards are charged per guest, {'priced' if prices else 'at'} {price} (an administrator may allow payment by the event's end).{unsure}")
    if req.ticket_price_mentioned:
        notes.append("Ticket prices cannot be set: the administrator sets the price per guest.")
    return estimate


def _guest_questions(req: EventRequirements, snapshot: dict[str, Any], notes: list[str]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Source]]:
    """RSVP and food preference: the user's choices, unless the invitations are print-only or the administrator switched them off."""
    off = {"rsvp": {"enabled": False, "last_date": None}, "food": {"enabled": False, "options": []}}
    sources = {"rsvp": Source.USER, "food_preference": Source.USER}
    if req.invitation_type == "PRINT":
        notes.append("A print-only event has no RSVP and no food preference.")
        return off["rsvp"], off["food"], sources
    rsvp, food = off["rsvp"], off["food"]
    if not snapshot.get("rsvp_enabled", True):
        sources["rsvp"] = Source.PLATFORM
        notes.append("RSVP is switched off by the administrator.")
    elif req.rsvp:
        last = resolve_dates(req.rsvp_last_date or "", _now().date())
        rsvp = {"enabled": True, "last_date": last.start if last else None}
    if not snapshot.get("food_enabled", True):
        sources["food_preference"] = Source.PLATFORM
        notes.append("The food preference question is switched off by the administrator.")
    elif req.food:
        food = {"enabled": True, "options": req.food_options}
    return rsvp, food, sources


def draft_plan(state: EventAgentState) -> dict[str, Any]:
    """The plan, built from the user's answers and the platform's settings."""
    req = EventRequirements.model_validate(state.get("requirements") or {})
    settings = get_settings()
    notes: list[str] = []
    now = _now()
    window = event_window(req.model_dump(), now.date(), now.tzinfo)
    assert window is not None  # validate_requirements has already checked it
    start, end = window
    notes.append(f"Times are in {settings.default_time_zone}, the platform's time zone.")

    if req.session_choice == "SINGLE":
        sessions = [{"title": settings.default_session_name, "start": start, "end": end}]
    else:
        sessions = []
        if len(req.sessions) > 1:
            notes.append(f"'{req.sessions[0].name}' is the entry session: it is created first.")
        for item in req.sessions:
            times = session_window(item.model_dump(), start, now.date())
            assert times is not None
            sessions.append({"title": item.name, "start": times[0], "end": times[1], "description": item.description})

    snapshot = state.get("platform") or {}
    rsvp, food, sources = _guest_questions(req, snapshot, notes)
    if snapshot and not snapshot.get("features_known"):
        notes.append("The administrator's event settings could not be read, so RSVP and food preference are not yet confirmed as available.")
    if not req.category_id:
        notes.append("The category is not yet matched to the platform's catalogue.")
    billing = _billing(req, _rates(snapshot), notes)
    if not req.card_id:
        notes.append("No card is made for this kind of event yet, so the standard card is used.")
    notes.append("Entry rules keep Add Event's defaults: check them and the card in the app before sending invitations.")
    notes.append("The event is live as soon as it is created. Guests receive nothing until invitations are sent from the app.")

    given = ("title", "category", "location", "date", "start_time", "end_time", "host_name", "contact_number", "invitation_type", "sessions")
    provenance = {name: Source.USER for name in given} | sources | {"time_zone": Source.PLATFORM}
    if req.description_choice == "TEXT":
        provenance["description"] = Source.USER
    if req.expected_guests:
        provenance["expected_guests"] = Source.USER

    draft = {
        "version": 3,
        "title": req.title,
        "description": req.description if req.description_choice == "TEXT" else None,
        "category": {
            "name": req.category, "category_id": req.category_id, "subcategory": req.subcategory if req.subcategory_id else None,
            "subcategory_id": req.subcategory_id, "status": "resolved" if req.category_id else "unresolved",
        },
        "organizer": {"organizer_id": req.organizer_id, "name": req.organizer_name} if req.organizer_id else None,
        "location": {"name": req.location},
        "host": {"name": req.host_name, "contact_number": req.contact_number},
        "schedule": {"start": start, "end": end, "time_zone": settings.default_time_zone},
        "invitation_type": req.invitation_type,
        "rsvp": rsvp,
        "food_preference": food,
        "sessions": sessions,
        "requested_session_count": req.session_count,
        "billing": billing,
        "provenance": provenance,
        "notes": notes,
    }
    if req.card_id:
        draft["card"] = {"card_id": req.card_id, "name": req.card_name}
    return {"event_plan": draft, "node_trace": ["draft_plan"]}


def validate_plan(state: EventAgentState) -> dict[str, Any]:
    """Check the draft against the EventPlan schema; only a valid plan leaves the subgraph."""
    try:
        plan = EventPlan.model_validate(state.get("event_plan") or {})
    except ValidationError as exc:
        details = [f"{'.'.join(map(str, e['loc'])) or 'plan'}: {e['msg']}" for e in exc.errors()]
        return _failure(PlanningError(code="INVALID_PLAN", message="The plan does not meet the platform's rules.", details=details), "validate_plan")
    return {"event_plan": plan.model_dump(mode="json"), "status": "plan_ready", "node_trace": ["validate_plan"]}


def planning_failed(state: EventAgentState) -> dict[str, Any]:
    """End safely with the structured error; nothing half-built is passed on."""
    error = state.get("planning_error") or {}
    return {
        "status": "planning_failed",
        "errors": [f"Planning failed: {error.get('message', 'unknown error')}"],
        "node_trace": ["planning_failed"],
    }
