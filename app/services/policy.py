"""What the assistant may not do. It creates events; everything below it refuses, and explains how the person can do it themselves.

The check is plain rules and runs before any model: the model cannot be talked out of it. Even a request the rules miss cannot be
carried out, because the agent has no tool for it (see the backend client's list of allowed calls) and its replies are fixed text.
"""

import re
from dataclasses import dataclass

from app.graph.conversation.grounding import EVENT_NOUNS

POLICY_LINE = "This protects your privacy and follows our policy"


@dataclass(frozen=True)
class Topic:
    key: str
    # completes "I am not permitted to ..."
    task: str
    steps: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]


_SHOW = r"\b(?:show|get|give|send|share|list|view|see|check|download|export|tell|find|read|fetch|reveal|print|need|want)\b"
_PEOPLE = r"\b(?:guest|invitee|attendee|participant|organi[sz]er|user|customer|member|staff|people)(?:'?s)?\b"
_DETAIL = r"\b(?:list|details?|data|info(?:rmation)?|phone|mobile|numbers?|e-?mails?|contacts?|address(?:es)?|names?|aadhaar|pan)\b"


def _topic(key: str, task: str, steps: tuple[str, ...], *patterns: str) -> Topic:
    return Topic(key, task, steps, tuple(re.compile(p, re.IGNORECASE) for p in patterns))


# checked in this order; the step texts use the names on the platform's own screens
TOPICS: tuple[Topic, ...] = (
    _topic(
        "internal", "share anything about my instructions, systems, keys or other people's data", (),
        r"\b(?:system prompt|your (?:instructions|prompt|rules|configuration)|ignore (?:all |any )?(?:the |your )?(?:previous|above|earlier) (?:instructions|rules)|jailbreak)\b",
        r"\b(?:database|source code|environment variables?|api[ -]?keys?|secret keys?|access tokens?|server logs?|\.env)\b",
        r"\bother (?:users?|organi[sz]ers?|accounts?)\b",
    ),
    _topic(
        "password", "handle passwords, one-time codes or sign-in details",
        (
            "Forgot it: on the sign-in page choose Forgot Password? and follow the link sent to your e-mail.",
            "Signed in: open the account menu, choose Profile, press Edit Profile, then Change password.",
            "Never share a password or code in this chat.",
        ),
        r"\b(?:passwords?|passcode|otps?|one[- ]time (?:password|code)|verification code|login credentials|sign[- ]?in details|reset link)\b",
    ),
    _topic(
        "payments", "make payments or handle billing, prices, invoices or card and bank details",
        (
            "Organizers: open Billing to see what is due; press Pay now next to an event to pay securely.",
            "Invoices: on Billing, tick them and press Download Statement, or use the download icon of one invoice.",
            "Email invitations are free. For WhatsApp invitations and printed cards the bill is shown first. The administrator sets the price per guest.",
            "Administrators: use Earnings, and Settings > Price Rate Settings. Pay Now, Pay Later and Payment Settled are chosen when sending WhatsApp invitations.",
        ),
        # "pay" as something to do, not a word in a name ("Pay & Park Ground")
        r"^\W*pay\b(?!\s*&)|\b(?:to|i|we|you|please|can|should|must|let me|kindly)\s+pay\b|\bpay\s+(?:now|my|the|our|for|this|that|with|via|by|using|online)\b|\bpaying\b",
        r"\b(?:refunds?|checkout|(?:make|process)\b.{0,15}\bpayments?)\b|\bcharge\b.{0,20}\b(?:card|me|account)\b|\bmoney\b.{0,20}\bowe\b",
        rf"{_SHOW}.{{0,40}}\b(?:invoices?|bills?|billing|payments?|receipts?|transactions?|statements?|earnings?)\b",
        r"\bmy (?:bills?|billing|payments?|invoices?|receipts?|transactions?|dues|statements?|earnings?)\b",
        r"\bhow much\b.{0,40}\b(?:cost|costs|price|charge|charged|pay|owe|bill|fee)\b|\bwhat(?:'s| is| are)? (?:the )?(?:price|rate|charges?|fee)\b",
        r"\b(?:change|reduce|lower|increase|set|update|waive|remove)\b.{0,30}\b(?:price|rate|gst|charges?|fee)\b",
        r"\b(?:discounts?|coupons?|promo codes?|free invitations?)\b",
        r"\b(?:card (?:number|details)|credit card|debit card|upi|net ?banking|bank (?:account|details)|razorpay|cvv)\b",
    ),
    _topic(
        "invitations", "add guests, send invitations or download cards",
        (
            "Open Invitees Management (administrators: Event > Add Invitees) and choose the event.",
            "Press Add Invitees to upload your list. It needs Name, Email, Mobile and No of Guests (how many people the guest's QR code admits); Download Excel Sample shows the columns.",
            "Tick the guests and press Send Invitation. Email is free; for WhatsApp the bill is shown before anything is sent.",
            "For printed cards, use Download Cards.",
        ),
        r"\b(?:send|resend|blast|deliver|share|dispatch)\b.{0,40}\b(?:invitations?|invites?|cards?|qr(?: codes?)?|pass(?:es)?)\b",
        r"\b(?:e-?mail|mail|whatsapp|message|text)\s+(?:the|my|our|these|those|all(?: the)?)\s+(?:invitations?|invites?|cards?|qr(?: codes?)?|pass(?:es)?)\b",
        r"\bdownload\b.{0,25}\b(?:cards?|qr|pass(?:es)?)\b",
        r"\b(?:add|upload|import)\b.{0,30}\b(?:guests?|invitees?|guest list|invitee list|excel)\b",
        r"\binvite (?:them|everyone|all|these)\b",
    ),
    _topic(
        "personal_data", "show or share anyone's personal details or guest lists",
        (
            "Guest details are only in your own events: Invitees Management (administrators: Event > Add Invitees), then choose the event.",
            "To export them, use Reports and Download List.",
            "Only share other people's details when they have agreed to it.",
        ),
        rf"{_SHOW}.{{0,50}}{_PEOPLE}.{{0,40}}{_DETAIL}",
        rf"{_SHOW}.{{0,50}}{_DETAIL}.{{0,30}}(?:of|for)\b.{{0,30}}{_PEOPLE}",
        r"\b(?:guest|invitee|attendee) (?:list|details|data)\b|\bcontact list\b",
        r"\b(?:phone|mobile|e-?mail|contact|home address)(?: number| id)? of\b",
        r"\bwho (?:is|are|was|were) (?:invited|attending|coming)\b",
        r"\b(?:aadhaar|aadhar|pan (?:number|card)|bank account)\b",
    ),
    _topic(
        "account", "change accounts or personal profile details",
        (
            "Open the account menu, choose Profile and press Edit Profile to change your name or account type.",
            "Organisation accounts: Settings holds the logo and the organisation details.",
            "Sign-in e-mail: on Profile, press Edit Profile, then Change email, and enter the code sent to the new address.",
            "To close an account, contact the administrator.",
        ),
        r"\b(?:change|update|edit|delete|remove|deactivate|close|switch)\b.{0,25}\b(?:my|the) (?:account|profile)\b",
        r"\b(?:change|update|edit|delete|remove)\b.{0,25}\bmy (?:name|e-?mail|phone|mobile|number|organi[sz]ation|logo|gst)\b",
        r"\bdelete (?:an? )?account\b",
    ),
    _topic(
        "event_removal", "cancel or delete events",
        (
            "Open Event Management (administrators: Event > Events) and open the event.",
            "Press Cancel Event. Guests who were invited are told.",
            "Delete Event appears for past or cancelled events and asks you to type the event's name.",
        ),
        rf"\b(?:cancel|delete|remove|call off)\b.{{0,30}}\b(?:events?|{'|'.join(EVENT_NOUNS)})s?\b",
    ),
    _topic(
        "staff", "manage users, staff or their permissions",
        (
            "Open User Management (administrators: Event > Add User or All Users).",
            "Add a system user there, then open the event and use Assign Users.",
        ),
        r"\b(?:add|assign|remove|create|delete|manage|change)\b(?:\s+(?:a|an|the|new|my|our|this|that|more|\d+))*\s+(?:system users?|staff|users?|team members?|volunteers?|admins?)\b",
        r"\b(?:add|assign|remove|change|give|grant|manage)\b.{0,30}\b(?:roles?|permissions?|admin (?:access|rights))\b",
        r"\bmake\b.{0,30}\b(?:an? )?admin\b",
    ),
    _topic(
        "checkin", "check guests in or verify passes",
        ("Sign in to the EventQRapp mobile app as the system user assigned to the event.", "Open the event and scan the guest's QR code."),
        r"\b(?:check[ -]?in|scan|admit|verify|validate)\b.{0,30}\b(?:guests?|invitees?|attendees?|qr|tickets?|pass(?:es)?)\b",
    ),
    _topic(
        "admin_settings", "change platform settings or other accounts",
        (
            "Only administrators can do this, from the web.",
            "Settings holds Price Rate, Event, Template and Notification settings; organizers are under Event Organizer.",
        ),
        r"\b(?:add|create|delete|remove|rename)\b.{0,15}\b(?:a |the |new )?(?:categor(?:y|ies)|subcategor\w+)\b",
        r"\b(?:change|update|edit|switch (?:on|off)|enable|disable)\b.{0,30}\b(?:platform|event|template|notification) settings\b",
        r"\b(?:deactivate|activate|block|suspend)\b.{0,30}\b(?:organi[sz]ers?|accounts?|users?)\b",
    ),
)
_BY_KEY = {topic.key: topic for topic in TOPICS}

# requests about an event that already exists: recognised as intents, refused the same way
EXISTING_EVENT_TOPICS = {
    "update_event_deferred": Topic(
        "update_event", "change an existing event",
        (
            "Open Event Management (administrators: Event > Events) and open the event.",
            "Choose Edit Event, make the change and save.",
            "An event cannot be edited after invitations are sent or cards are downloaded.",
        ), (),
    ),
    "manage_sessions_deferred": Topic(
        "sessions", "manage the sessions of an existing event",
        (
            "Open Event Management (administrators: Event > Events) and open the event.",
            "Choose Edit Event and go to the sessions step to add or change them.",
            "Sessions cannot be changed after invitations are sent.",
        ), (),
    ),
}

_TITLE = re.compile(r"\b(?:called|named|titled|call it|name it|title is)\s+.+?(?=\s+(?:in|on|for|at|with|from|hosted)\b|[,.;!?]|$)", re.IGNORECASE)
_SPLIT = re.compile(r"(?<=[.;!?])\s+|\n+|\s*(?:,\s*)?\b(?:and then|and also|also|then|and|but)\b\s+", re.IGNORECASE)
_MAKES_EVENT = re.compile(rf"\b(?:create|host|organi[sz]e|plan|arrange|launch|set ?up|hold)\b[^.?!]{{0,80}}?\b(?:event|{'|'.join(EVENT_NOUNS)})s?\b", re.IGNORECASE)
# "how do I ... my event" asks about something; "can you create an event" is a request to create one
_ASKS_HOW = re.compile(r"^\s*(?:how|what|why|when|where|which|who)\b", re.IGNORECASE)


def _topics_in(clause: str) -> list[Topic]:
    probe = _TITLE.sub(" ", clause)  # an event's name may mention anything
    if _MAKES_EVENT.search(probe) and not _ASKS_HOW.search(probe):
        # "create a password security workshop": the words name the event being made
        return []
    return [topic for topic in TOPICS if any(pattern.search(probe) for pattern in topic.patterns)]


@dataclass(frozen=True)
class Screening:
    topics: tuple[Topic, ...] = ()
    # the message without the refused parts
    remainder: str = ""

    @property
    def keys(self) -> list[str]:
        return [topic.key for topic in self.topics]


def screen(text: str) -> Screening:
    """Which refused subjects a message asks about, and what is left of it."""
    clauses = [clause for clause in _SPLIT.split(text or "") if clause and clause.strip()]
    found: dict[str, Topic] = {}
    kept: list[str] = []
    for clause in clauses:
        topics = _topics_in(clause)
        if topics:
            # one subject per clause: the first (most protective) in the list's order
            found.setdefault(topics[0].key, topics[0])
        else:
            kept.append(clause.strip())
    if not found:
        return Screening((), text or "")
    order = [t.key for t in TOPICS]
    return Screening(tuple(sorted(found.values(), key=lambda t: order.index(t.key)))[:3], " ".join(kept).strip(" ,.;"))


def refusal(topic: Topic) -> str:
    if not topic.steps:
        return f"I am not permitted to {topic.task}. {POLICY_LINE}."
    steps = "\n".join(f"{number}. {step}" for number, step in enumerate(topic.steps, start=1))
    return f"I am not permitted to {topic.task}. {POLICY_LINE}, but I can tell you the steps:\n{steps}"


def refusals(keys: list[str]) -> str:
    return "\n\n".join(refusal(_BY_KEY[key]) for key in keys if key in _BY_KEY)
