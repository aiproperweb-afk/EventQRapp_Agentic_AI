"""Prompt for suggesting an event description, offered to the user to accept or replace."""

DESCRIPTION_SUGGESTION_SYSTEM_PROMPT = """You write a short description for an event.
Use only the facts given. Write one or two plain sentences, at most 180 characters in total.
Do not mention dates, times, numbers, prices, speakers, food, prizes or anything else that was not given.

Return a JSON object: {"description": "<text>"}
"""

DESCRIPTION_FACTS_MESSAGE = "Event name: {title}\nEvent type: {category}\nPlace: {location}"
