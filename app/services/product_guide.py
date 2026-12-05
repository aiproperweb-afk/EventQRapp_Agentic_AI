"""What Lumi says about EventQRapp itself.

The organizer's flow follows the website's own "How it works" guide; the system user's flow follows the mobile app's screens (the
website cannot describe it, being a mobile-only part of the product). Lumi speaks in the first person, as part of the product.
Nothing here names a price: prices are set by the administrator and shown on the bill. Each text stays short enough to be read aloud
(the voice service takes at most 2,500 characters), and numbered lists follow their heading directly, with no blank line between.
"""

import re
from typing import Literal

PRODUCT_TOUR = """Hello, and a very warm welcome to **EventQRapp**! I'm *Lumi*, and I'm delighted to walk you through how we take you *from invitation to entry*.

**How your event comes together with us**
1. **Sign in:** create your organizer account, or continue with Google.
2. **Create your event:** add the name, category, *date and time*, and the venue on the map.
3. **Pick your card:** choose one of our templates or upload your own design, and preview it on a phone screen.
4. **Set your rules:** *RSVP* with a last date, *food preferences*, attendee limits and who may enter.
5. **Add sessions:** such as Entry, Lunch or Dinner, each with its own time and guest list.
6. **Add your guests:** download our sample Excel sheet, fill it in, upload it, then check and correct the list.
7. **Pay and send:** review the charges, complete any payment due, and send each guest a personal *QR invitation* by email and WhatsApp.
8. **Prepare your team:** add *system users* and assign them to events and sessions.
9. **On the day:** your team scans guests in with our mobile app while you watch attendance *live*.
10. **Afterwards:** view and download your **reports**.

Here in this chat I can help you create, edit or cancel events, add or remove guests, and add and assign staff, and I'll always ask before changing anything. Payments and sending invitations stay safely in your hands.

Would you like me to explain the *system user* flow too, or shall we start your first event together?"""

STAFF_TOUR = """Of course, I'd be happy to explain how our **system users** work. They are your *check-in team*, and they use the **EventQRapp mobile app**.

**Getting them ready**
1. The organizer adds each person with their *name, email, phone* and a *temporary password*.
2. The organizer assigns them to the right **events and sessions**.
3. The person receives that password from the organizer, and should change it after signing in.

**On the event day**
1. They open the app, choose **System User** and sign in.
2. Their home screen shows only their own events, under *Current Event* and *Upcoming Events*.
3. They open an event and choose a **session** to see its guest list, with totals of who is in and who is pending.
4. They tap **Scan QR**, allow the camera, and point it at the guest's code.
5. A green screen confirms the entry with the guest, session and time. A pass for a family also shows *how many of them are in*.
6. If a code cannot be accepted, the screen calmly says why, for example it was *already used* or the session *has not started*.
7. If a guest has no code at hand, they can find them in the list and use **Check In Manually**.

Scanning works only while a session is open, and needs an internet connection. They can also *download the session's guest list* showing who has checked in.

Is there any step you would like me to explain further?"""

# What the model is given, so that follow-up questions and other languages are answered from the same facts
KNOWLEDGE = f"""About the product (you are part of it: speak in the first person, as "I", "we" and "our"):
{PRODUCT_TOUR}

About system users (check-in staff, mobile app only):
{STAFF_TOUR}"""

_EXPLAIN = re.compile(
    r"\b(?:what(?:'s| is| are| does| do| can)|how(?: does| do| can| to| is| are| will)?|tell me|explain|describe|walk me through|guide me|"
    r"show me how|know (?:more )?about|about|flow|process|work(?:s|ing)?|overview)\b",
    re.IGNORECASE,
)
_PRODUCT = re.compile(r"\bevent\s*qr\s*app\b|\b(?:your|this|our) (?:app|product|platform|website|service|software)\b|\b(?:product|app|platform) flow\b", re.IGNORECASE)
_STAFF = re.compile(r"\b(?:system[\s-]*users?|check[\s-]*in (?:staff|team)|gate (?:staff|team)|scanning (?:staff|team))\b", re.IGNORECASE)
# a request to do something is not a request to hear about it
_DO_IT = re.compile(r"^\W*(?:please\s+|can you\s+|could you\s+|kindly\s+)?(?:add|create|assign|remove|delete|check[\s-]*in|scan|send|change|edit|cancel)\b", re.IGNORECASE)


def about(text: str) -> Literal["product", "staff"] | None:
    """Whether the message asks to be told about EventQRapp or about how system users work."""
    said = (text or "").strip()
    if not said or _DO_IT.match(said):
        return None
    # in other scripts the product's name is enough to know what is asked about; the model answers in that language
    foreign = any(ord(ch) > 0x0900 and ch.isalpha() for ch in said)
    if _STAFF.search(said) and (foreign or _EXPLAIN.search(said)):
        return "staff"
    if _PRODUCT.search(said) and (foreign or _EXPLAIN.search(said)):
        return "product"
    return None


def written_answer(text: str) -> str | None:
    """The ready-written tour for a question asked in English; None when the model should answer (another language)."""
    subject = about(text)
    if subject is None or any(ch.isalpha() and not ch.isascii() for ch in text):
        return None
    # "how do I add staff in this app?" is a particular question, answered by the model from the same facts
    if re.search(r"\b(?:add|create|assign|remove|delete|edit|change|upload|download|send|pay)\b", text, re.IGNORECASE):
        return None
    return STAFF_TOUR if subject == "staff" else PRODUCT_TOUR
