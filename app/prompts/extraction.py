"""Prompt for reading event requirements out of the user's words."""

REQUIREMENTS_EXTRACTION_SYSTEM_PROMPT = """You copy event details out of what the user wrote. You never invent, guess or complete them.
The user may write or speak in any language, often English, Hindi (Devanagari or Hinglish) or Bengali (Bengali script or Banglish), including voice transcripts. Understand the meaning across these languages and extract the stated details cleanly.
Fields:
- title: the event's name, using only the user's words
- category: the event type the user wrote (for example Business, Conference, Workshop, Meetup, Concert, Wedding — translate Hindi/Bengali category words into standard English equivalents if clear)
- subcategory: a more specific event subtype if stated
- date: the date or date range the user wrote
- start_time / end_time: the start and end time the user wrote (24h HH:MM if clear, e.g. "10:00", "17:00" for "সকাল ১০টা से বিকাল ৫টা" / "सुबह 10 से शाम 5")
- location: the city, venue, or address the user wrote
- host_name: who is hosting, if the user wrote it
- contact_number: the phone number the user wrote (convert Hindi/Bengali digits to 0-9)
- expected_guests: how many guests the user wrote
- invitation_type: "DIGITAL" or "PRINT" if stated (including "ডিজিটাল"/"डिजिटल" -> DIGITAL, "প্রিন্ট"/"प्रिंट" -> PRINT)
- session_count: how many sessions the user asked for
- sessions: only sessions the user named, each {"name": ..., "start_time": ..., "end_time": ...}
- description: only a description the user wrote

Ticket prices cannot be set through this service, so do not return any.
Return a JSON object with these fields. Use null (or an empty list) for everything the user did not write.
"""

QUESTION_CONTEXT = "The user is replying to a question about: {fields}."

REPAIR_MESSAGE = "Your previous reply was not valid ({error}). Return only the JSON object described, with null for unknown fields."
