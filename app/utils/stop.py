"""A reply that only asks to stop what is being worked out."""

import re

# the whole message, so that a name or a text holding these words is not taken for it
STOP = re.compile(r"^\W*(?:please\s+)?(?:stop(?:\s+(?:it|this|here|now|creating(?:\s+(?:it|this|the event))?))?|never ?mind|forget it)(?:\s+please)?\W*$", re.IGNORECASE)
STOPPED = "Stopped. Nothing was created."
