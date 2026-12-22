"""Detect a request to search the client's own Little Nate history.

A line such as "Search for pride and shame in our conversation history"
is a memory lookup. It is not a web search.
"""

from __future__ import annotations

import re

_HISTORY = re.compile(
    r"\b("
    r"conversation history|chat history|our conversations?|"
    r"past conversations?|previous conversations?|"
    r"memory search|browse by story"
    r")\b",
    re.I,
)
_LOOK = re.compile(r"\b(search|find|look|pin|bookmark|pull up|show)\b", re.I)


def is_conversation_history_search(text: str) -> bool:
    raw = (text or "").strip()
    if len(raw) < 8:
        return False
    if not _HISTORY.search(raw):
        return False
    return bool(_LOOK.search(raw) or "history" in raw.lower())
