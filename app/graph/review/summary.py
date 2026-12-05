"""The plan as the user is asked to decide on it: every detail with where it came from, the price, and what approving means."""

from typing import Any

from app.schemas.plan import EventPlan, Source
from app.services.billing_rates import price_line
from app.utils.dates import clock_label, date_label

_KINDS = {"DIGITAL": "Digital (e-mail and WhatsApp)", "PRINT": "Printed cards", "BOTH": "Both digital and printed"}
LIVE = "The event is live as soon as it is created. Guests receive nothing until you send invitations."


def render_summary(plan: dict[str, Any], revision: int) -> str:
    p = EventPlan.model_validate(plan)

    def source(name: str) -> str:
        return "set by the platform" if p.provenance.get(name) == Source.PLATFORM else "from you"

    def when(moment) -> str:
        return f"{date_label(moment.date())}, {clock_label(moment.time())}"

    kind = " > ".join(filter(None, (p.category.name, p.category.subcategory)))
    unmatched = "" if p.category.status == "resolved" else "; not matched to the platform's list"
    rows = [
        ("Event name", p.title, source("title")),
        ("Type", kind, source("category") + unmatched),
        *([("Organizer", p.organizer.name or "you", "from the sign-in or your choice")] if p.organizer else []),
        ("Location", p.location.name, source("location")),
        ("Host", p.host.name, source("host_name")),
        ("Contact number", p.host.contact_number, source("contact_number")),
        ("Starts", when(p.schedule.start), source("start_time")),
        ("Ends", when(p.schedule.end), source("end_time")),
        ("Time zone", p.schedule.time_zone, source("time_zone")),
        ("Invitations", _KINDS[p.invitation_type], source("invitation_type")),
        *([("Card design", p.card.name, "made for this kind of event")] if p.card else []),
        ("RSVP", f"until {date_label(p.rsvp.last_date)}" if p.rsvp.last_date else "No", source("rsvp")),
        ("Food preference", ", ".join(p.food_preference.options) or "Not asked", source("food_preference")),
        ("Description", p.description or "None", source("description") if p.description else "from you"),
    ]
    sessions = "; ".join(f"{s.title} {when(s.start)} to {when(s.end)}" for s in p.sessions)
    rows.append(("Sessions", sessions, source("sessions")))

    bill = p.billing
    assumed = " (usual figures: yours could not be read)" if "assumed_default" in (bill.rate_source, bill.gst_source) else ""
    figures = (
        f"Prices per guest, set by the administrator: {price_line(bill.channel_rates)}, plus {bill.gst_percent}% GST"
        if bill.channel_rates else f"Price per guest, set by the administrator: ₹{bill.rate_per_invitee} + {bill.gst_percent}% GST"
    )
    per_guest = (
        f"{figures}{assumed}. "
        "Creating the event is not charged; invitations and printed cards are charged per guest."
    )
    price = [per_guest]
    most = ", at the most they can come to" if bill.channel_rates else ""
    if bill.total is not None:
        price.append(f"Estimate for {bill.expected_guests} guests, if all are charged{most}: ₹{bill.subtotal} + ₹{bill.gst} GST = ₹{bill.total}.")
    # the notes that say the same as the lines above are not repeated
    notes = [n for n in p.notes if not n.startswith(("Creating the event is not charged", "Estimated cost", "The event is live"))]
    parts = [
        f"Here is your event plan, version {revision}. Please check it.",
        "\n".join(f"- {label}: {value} ({came})" for label, value, came in rows),
        "\n".join(price),
        "Notes:\n" + "\n".join(f"- {note}" for note in notes) if notes else "",
        LIVE,
    ]
    return "\n\n".join(filter(None, parts))
