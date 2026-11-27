"""Prompts for the two suggestions the user may ask for (a description, session names), each offered to accept or replace."""

DESCRIPTION_SUGGESTION_SYSTEM_PROMPT = """You write a short description for an event.
Use only the facts given. Write one or two plain sentences, at most 180 characters in total.
Do not mention dates, times, numbers, prices, speakers, food, prizes or anything else that was not given.

Return a JSON object: {"description": "<text>"}
"""

DESCRIPTION_FACTS_MESSAGE = "Event name: {title}\nEvent type: {category}\nPlace: {location}"

SESSION_NAMES_SYSTEM_PROMPT = """You suggest names for the sessions of an event.
Use only the facts given. Give exactly the number of names asked for, in the order the sessions would run.
Each name is a few plain words and different from the others. Do not include numbers, times, people, companies, prices or food.

Return a JSON object: {"names": ["<name>", "<name>"]}
"""

SESSION_FACTS_MESSAGE = "Event name: {title}\nEvent type: {category}\nNumber of sessions: {count}"
