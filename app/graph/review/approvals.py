"""What an approval is worth: the exact plan a user approved, checked again by whatever is about to act on it.

The write tools (`app/tools/custom/`) call `require_approval` and send only what it returns. The graph's own state is not proof of anything.
"""

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.schemas.plan import EventPlan
from app.services.approval_service import ApprovalService
from app.services.platform import Platform


class ApprovalRequiredError(Exception):
    """There is no approval that allows this plan to be acted on. The message says why."""


def plan_digest(plan: dict[str, Any]) -> str:
    """A fingerprint of a plan's exact content."""
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def approval_id(thread_id: str, revision: int, digest: str) -> str:
    """The same plan version on the same thread always gets the same id, so opening it twice makes one record."""
    return str(uuid5(NAMESPACE_URL, f"lgpsm-approval:{thread_id}:{revision}:{digest}"))


def cannot_check(platform: Platform) -> str:
    """Why a signed-in user's plan cannot be checked against the platform right now, or ""."""
    if platform.user is None:
        return ""
    if platform.categories() is None:
        return "The platform's list of event types cannot be read right now"
    if not platform.features().known:
        return "The platform's event settings cannot be read right now"
    return ""


def plan_problem(plan: EventPlan, platform: Platform, now: datetime) -> str:
    """Why the platform would no longer take this plan as it was approved, or ""."""
    if reason := cannot_check(platform):
        return f"{reason}."
    if plan.schedule.start <= now:
        return "The event's start has passed."
    if platform.user is None:
        return "Nobody is signed in."
    categories = platform.categories() or []
    chosen = next((c for c in categories if c.id == plan.category.category_id), None)
    if chosen is None:
        return "The event type is not matched to an active one on the platform."
    if chosen.subcategories and plan.category.subcategory_id not in {s.id for s in chosen.subcategories}:
        return "The kind of event is no longer available."
    cards = platform.cards()
    if plan.card and cards is not None and plan.card.card_id not in {str(c["_id"]) for c in cards}:
        return "The card design is no longer available."
    organizer_id = plan.organizer.organizer_id if plan.organizer else None
    if platform.user.role == "ADMIN":
        if not organizer_id or platform.organizer(organizer_id) is None:
            return "The organizer is not available."
    elif organizer_id and organizer_id != platform.user.user_id:
        return "The plan is for another organizer."
    features = platform.features()
    if (plan.rsvp.enabled and not features.rsvp) or (plan.food_preference.enabled and not features.food_preference):
        return "The administrator has switched off something the plan uses."
    rates = platform.price(organizer_id)
    now_priced = dict(rates.channels) or None
    if now_priced or plan.billing.channel_rates:
        changed = now_priced != plan.billing.channel_rates or Decimal(rates.gst_percent) != plan.billing.gst_percent
    else:
        changed = (Decimal(rates.rate_per_invitee), Decimal(rates.gst_percent)) != (plan.billing.rate_per_invitee, plan.billing.gst_percent)
    if changed:
        return "The price per guest or GST has changed since the plan was approved."
    return ""


def require_approval(
    approvals: ApprovalService, *, approval_id: str, thread_id: str, user_id: str, platform: Platform, now: datetime,
    event_exists: bool = False,
) -> dict[str, Any]:
    """The approved plan, when this user approved exactly it, it is the thread's latest version and the platform would still take it.

    `event_exists` is for finishing what has been started: once the approved event is on the platform (the write tools know this from
    their own records, never from a caller), the platform is not asked again whether it would take the plan. What is left belongs
    to that event, and the backend checks each request. Raises ApprovalRequiredError otherwise.
    """
    record = approvals.get(approval_id)
    # another user's approval, or another conversation's, is treated as missing
    if record is None or record["thread_id"] != thread_id or record["user_id"] != user_id:
        raise ApprovalRequiredError("There is no approval for this plan.")
    if record["status"] != "approved" or record["decider"] != user_id:
        raise ApprovalRequiredError("This plan has not been approved.")
    latest = approvals.latest(thread_id)
    if latest is None or latest["approval_id"] != approval_id:
        raise ApprovalRequiredError("A newer version of the plan exists: it needs its own approval.")
    if plan_digest(record["snapshot"]) != record["digest"]:
        raise ApprovalRequiredError("The approved plan has been altered.")
    if platform.user is None or platform.user.user_id != user_id:
        raise ApprovalRequiredError("The signed-in user is not the one who approved the plan.")
    if not event_exists and (reason := plan_problem(EventPlan.model_validate(record["snapshot"]), platform, now)):
        raise ApprovalRequiredError(reason)
    return record["snapshot"]
