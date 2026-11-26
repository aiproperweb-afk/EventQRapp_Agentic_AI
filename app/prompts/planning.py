"""Prompt for the one part of a draft plan the model may propose."""

PLAN_REFINEMENT_SYSTEM_PROMPT = """You write a short description for an event.
Use only the facts given. Write one or two plain sentences, at most 180 characters in total.
Do not mention dates, times, numbers, prices, speakers, food, prizes or anything else that was not given.

Return a JSON object: {"description": "<text>"}
"""

PLAN_FACTS_MESSAGE = "Event name: {title}\nEvent type: {category}\nPlace: {location}"
