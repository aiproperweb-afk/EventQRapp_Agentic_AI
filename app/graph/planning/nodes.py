"""Planning subgraph nodes (Phase 5): complete requirements become one typed EventPlan.

The draft is built by code from what the user confirmed; the model may only suggest a description. Whatever the agent fills in
itself is recorded as a suggestion and listed under the plan's assumptions.
"""

import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.core.config import get_settings
from app.graph.state import EventAgentState
from app.prompts.planning import PLAN_FACTS_MESSAGE, PLAN_REFINEMENT_SYSTEM_PROMPT
from app.schemas.plan import (
    DESCRIPTION_MAX_LENGTH,
    EventPlan,
    PlanningError,
    PlanSuggestions,
    Source,
    requirement_problems,
)
from app.schemas.requirements import EventRequirements, get_missing_fields
from app.services.billing_rates import BillingRates, default_rates, price_for
from app.services.llm import get_chat_model
from app.services.platform import current_platform
from app.utils.dates import resolve_dates, resolve_times

REFINEMENT_ATTEMPTS = 2
# a suggested description may not smuggle in facts nobody gave (numbers, prices, blanks to fill in)
_UNSUPPORTED_CLAIM = re.compile(r"\d|[$₹€£\[\]{}<>]|\b(?:free|rs|inr|usd|rupees|prizes?|speakers?|refreshments|lunch|dinner)\b", re.IGNORECASE)


def _failure(error: PlanningError, node: str) -> dict[str, Any]:
    return {"planning_error": error.model_dump(), "event_plan": None, "node_trace": [node]}


def receive_requirements(state: EventAgentState) -> dict[str, Any]:
    """Accept only requirements a plan can be built from."""
    raw = state.get("requirements") or {}
    try:
        EventRequirements.model_validate(raw)
    except ValidationError as exc:
        return _failure(PlanningError(code="INVALID_REQUIREMENTS", message="The requirements are not valid.", details=[e["msg"] for e in exc.errors()]), "receive_requirements")

    missing = get_missing_fields(raw)
    if missing:
        return _failure(PlanningError(code="MISSING_REQUIREMENTS", message=f"Planning needs: {', '.join(missing)}.", fields=missing), "receive_requirements")

    settings = get_settings()
    problems = requirement_problems(raw, datetime.now(ZoneInfo(settings.default_time_zone)), settings.default_start_time)
    if problems:
        return _failure(PlanningError(code="INVALID_REQUIREMENTS", message=" ".join(problems.values()), fields=list(problems)), "receive_requirements")

    return {"status": "planning", "planning_error": None, "node_trace": ["receive_requirements"]}


def _schedule(req: EventRequirements, today: date, assumptions: list[str]) -> tuple[datetime, datetime, Source, Source]:
    settings = get_settings()
    zone = ZoneInfo(settings.default_time_zone)
    dates = resolve_dates(req.date or "", today)
    assert dates is not None  # receive_requirements has already read it
    assumptions.extend(dates.assumptions)

    times = resolve_times(req.time or "")
    start_source = end_source = Source.USER
    if times:
        start_time, end_time = times
    else:
        start_time, end_time = time.fromisoformat(settings.default_start_time), None
        start_source = Source.SUGGESTED
        assumptions.append(f"No start time was given: {start_time:%H:%M} is suggested.")
    start = datetime.combine(dates.start, start_time, tzinfo=zone)

    if end_time is None:
        end_source = Source.SUGGESTED
        end = datetime.combine(dates.end, time.fromisoformat(settings.default_end_time), tzinfo=zone)
        if end <= start:
            end = start + timedelta(hours=2)
        assumptions.append(f"No end time was given: {end:%H:%M} is suggested.")
    else:
        end = datetime.combine(dates.end, end_time, tzinfo=zone)
        if end <= start:
            end += timedelta(days=1)
            assumptions.append("The end time is read as being on the next day.")
    assumptions.append(f"Times are in {settings.default_time_zone}.")
    return start, end, start_source, end_source


def _sessions(req: EventRequirements, start: datetime, end: datetime, assumptions: list[str]) -> list[dict[str, Any]]:
    """The user's sessions, or the one entry session every event has. A missing time follows the event's own."""
    settings = get_settings()
    if not req.sessions:
        assumptions.append(f"One session, '{settings.default_session_name}', covers the whole event.")
        return [{"title": settings.default_session_name, "start": start, "end": end, "source": Source.SUGGESTED, "time_source": Source.SUGGESTED}]

    def at(value: str | None, name: str) -> datetime | None:
        if not value:
            return None
        found = resolve_times(value)
        if not found:
            assumptions.append(f"The time '{value}' of session '{name}' could not be read.")
            return None
        return datetime.combine(start.date(), found[0], tzinfo=start.tzinfo)

    sessions = []
    for item in req.sessions:
        begins, ends = at(item.start_time, item.name), at(item.end_time, item.name)
        complete = begins is not None and ends is not None
        if not complete:
            assumptions.append(f"Session '{item.name}' has no full time, so the event's own time is suggested.")
        sessions.append({
            "title": item.name, "start": begins or start, "end": ends or end, "description": item.description,
            "source": Source.USER, "time_source": Source.USER if complete else Source.SUGGESTED,
        })
    if end.date() > start.date():
        assumptions.append("Session times are placed on the first day.")
    return sessions


def _rsvp(req: EventRequirements, invitation_type: str, start: datetime, today: date, allowed: bool, assumptions: list[str]) -> tuple[dict[str, Any], Source]:
    if not allowed:
        assumptions.append("RSVP is switched off by the administrator, so guests are not asked to accept or decline.")
        return {"enabled": False, "last_date": None}, Source.SUGGESTED
    if invitation_type == "PRINT":
        assumptions.append("A print-only event has no RSVP.")
        return {"enabled": False, "last_date": None}, Source.USER
    if req.rsvp is False:
        return {"enabled": False, "last_date": None}, Source.USER
    last = max(today, start.date() - timedelta(days=1))
    assumptions.append(f"Guests are asked to accept or decline until {last:%d %B %Y}.")
    return {"enabled": True, "last_date": last}, Source.SUGGESTED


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
        },
        "node_trace": ["read_platform"],
    }


def _rates(snapshot: dict[str, Any]) -> BillingRates:
    if "rate_per_invitee" not in snapshot:
        return default_rates()
    return BillingRates(Decimal(snapshot["rate_per_invitee"]), Decimal(snapshot["gst_percent"]), snapshot["rate_source"], snapshot["gst_source"])


def _billing(req: EventRequirements, rates: BillingRates, assumptions: list[str]) -> dict[str, Any]:
    price = f"₹{rates.rate_per_invitee} per invitation + {rates.gst_percent}% GST"
    estimate: dict[str, Any] = {
        "rate_per_invitee": rates.rate_per_invitee, "gst_percent": rates.gst_percent,
        "rate_source": rates.rate_source, "gst_source": rates.gst_source,
    }
    if req.expected_guests:
        subtotal, gst, total = price_for(req.expected_guests, rates)
        estimate.update(expected_guests=req.expected_guests, subtotal=subtotal, gst=gst, total=total)
        assumptions.append(f"Estimated cost for {req.expected_guests} invitations: ₹{total} ({price}).")
    note = ""
    if rates.rate_source == "assumed_default":
        note = " The rate shown is the platform's usual one: your own rate, set by the administrator, could not be read."
    if rates.gst_source == "assumed_default":
        note += " The GST shown is the usual rate and could not be confirmed."
    assumptions.append(f"Creating the event is free. Each invitation sent or card downloaded is billed at {price}, paid before it goes out.{note}")
    if req.ticket_price_mentioned:
        assumptions.append("Ticket prices cannot be set: the administrator sets the price per invitation.")
    return estimate


def draft_plan(state: EventAgentState) -> dict[str, Any]:
    """The plan skeleton, built from confirmed requirements and the platform's own defaults."""
    req = EventRequirements.model_validate(state.get("requirements") or {})
    settings = get_settings()
    assumptions: list[str] = []
    today = datetime.now(ZoneInfo(settings.default_time_zone)).date()
    start, end, start_source, end_source = _schedule(req, today, assumptions)

    sessions = _sessions(req, start, end, assumptions)
    if req.session_count and req.session_count != len(req.sessions):
        assumptions.append(f"{req.session_count} sessions were asked for and {len(req.sessions)} are described so far.")

    invitation_type = req.invitation_type or "DIGITAL"
    if not req.invitation_type:
        assumptions.append("Invitations are sent digitally (email and WhatsApp); printed cards can be chosen instead.")
    snapshot = state.get("platform") or {}
    rsvp, rsvp_source = _rsvp(req, invitation_type, start, today, snapshot.get("rsvp_enabled", True), assumptions)
    if snapshot and not snapshot.get("features_known"):
        assumptions.append("The administrator's event settings could not be read; RSVP is assumed to be available.")
    assumptions.append("The standard invitation card is used.")
    if not req.category_id:
        assumptions.append("The category is not yet matched to the platform's catalogue.")
    billing = _billing(req, _rates(snapshot), assumptions)
    assumptions.append("The event is live as soon as it is created. Guests receive nothing until invitations are sent from the app.")

    provenance = {name: Source.USER for name in ("title", "category", "location", "date", "host_name", "contact_number")}
    provenance.update(
        start_time=start_source, end_time=end_source, time_zone=Source.SUGGESTED, rsvp=rsvp_source,
        invitation_type=Source.USER if req.invitation_type else Source.SUGGESTED,
    )
    if req.description:
        provenance["description"] = Source.USER
    if req.expected_guests:
        provenance["expected_guests"] = Source.USER

    draft = {
        "version": 2,
        "title": req.title,
        "description": req.description,
        "category": {
            "name": req.category, "category_id": req.category_id, "subcategory": req.subcategory if req.subcategory_id else None,
            "subcategory_id": req.subcategory_id, "status": "resolved" if req.category_id else "unresolved",
        },
        "organizer": {"organizer_id": req.organizer_id, "name": req.organizer_name} if req.organizer_id else None,
        "location": {"name": req.location},
        "host": {"name": req.host_name, "contact_number": req.contact_number},
        "schedule": {"start": start, "end": end, "time_zone": settings.default_time_zone},
        "invitation_type": invitation_type,
        "rsvp": rsvp,
        "sessions": sessions,
        "requested_session_count": req.session_count,
        "billing": billing,
        "provenance": provenance,
        "assumptions": assumptions,
    }
    return {"event_plan": draft, "node_trace": ["draft_plan"]}


def refine_plan(state: EventAgentState) -> dict[str, Any]:
    """Let the model suggest a description when the user gave none. It can change nothing else."""
    draft = dict(state.get("event_plan") or {})
    if draft.get("description"):
        return {"node_trace": ["refine_plan"]}

    prompt = [
        SystemMessage(content=PLAN_REFINEMENT_SYSTEM_PROMPT),
        HumanMessage(content=PLAN_FACTS_MESSAGE.format(title=draft["title"], category=draft["category"]["name"], location=draft["location"]["name"])),
    ]
    errors: list[str] = []
    suggestion = ""
    for _ in range(REFINEMENT_ATTEMPTS):
        try:
            result = get_chat_model().with_structured_output(PlanSuggestions).invoke(prompt)
            text = (PlanSuggestions.model_validate(result, from_attributes=True).description or "").strip()
        except Exception as exc:  # noqa: BLE001 - a suggestion is optional; the plan stands without it
            errors.append(f"Description suggestion error: {type(exc).__name__}")
            continue
        facts = f"{draft['title']} {draft['category']['name']} {draft['location']['name']}"
        claims = [m for m in _UNSUPPORTED_CLAIM.findall(text) if m.lower() not in facts.lower()]
        if text and len(text) <= DESCRIPTION_MAX_LENGTH and not claims:
            suggestion = text
            break
        prompt.append(HumanMessage(content=f"Too long or it adds facts that were not given. At most {DESCRIPTION_MAX_LENGTH} characters, no numbers."))

    assumptions = list(draft.get("assumptions") or [])
    provenance = dict(draft.get("provenance") or {})
    if suggestion:
        draft["description"] = suggestion
        provenance["description"] = Source.SUGGESTED
        assumptions.append("The description is a suggestion.")
    else:
        assumptions.append("No description was suggested; one can be added.")
    draft.update(assumptions=assumptions, provenance=provenance)
    return {"event_plan": draft, "errors": errors, "node_trace": ["refine_plan"]}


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
