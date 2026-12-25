"""Finish a client chat reply that stopped before the thought was done.

# QUANTUM-CRYSTAL-ARCH — clinical continuation after a truncated main-chat turn.
A colon, an open list cue, or a mid-word stop is treated as an unfinished
reply. The client already saw that text. The next turn carries only the rest.
"""

from __future__ import annotations

import re
from typing import Optional

_TERMINAL_RE = re.compile(r"""[.!?]["')\]]*\s*$""")
_OPEN_TAIL_RE = re.compile(r"""(?::|\*\*|[,;]|[-—–…]|\(|\+)\s*$""")
_WORD_END_RE = re.compile(r"[A-Za-z0-9]$")


def reply_looks_truncated(text: str) -> bool:
    """True when the delivered reply stops before a finished sentence or list."""
    raw = (text or "").strip()
    if len(raw) < 24:
        return False
    if raw.startswith("I'm having trouble connecting"):
        return False
    if _TERMINAL_RE.search(raw):
        return False
    if _OPEN_TAIL_RE.search(raw):
        return True
    if _WORD_END_RE.search(raw):
        return True
    return False


def continuation_user_message(partial: str, user_text: str = "") -> str:
    """Ask the model to finish only the unseen remainder."""
    seen = (partial or "").strip()
    asked = (user_text or "").strip()
    return (
        "The client already received this reply, and it stopped before the "
        "message was finished. Do not repeat any of the text below. Continue "
        "from the exact cutoff and finish the remaining sentences, list, or "
        "practice. Write only the missing remainder.\n\n"
        f"Client message:\n{asked}\n\n"
        f"Already delivered:\n{seen}"
    )


def merge_continuation(partial: str, continuation: str) -> str:
    """Join the delivered reply with a remainder, dropping a repeated prefix."""
    base = (partial or "").rstrip()
    extra = (continuation or "").strip()
    if not base:
        return extra
    if not extra:
        return base
    if extra.startswith(base):
        extra = extra[len(base):].strip()
    else:
        limit = min(len(base), len(extra), 240)
        for size in range(limit, 23, -1):
            if extra.startswith(base[-size:]):
                extra = extra[size:].lstrip(" \n")
                break
    if not extra:
        return base
    joiner = "\n" if base.endswith(":") else " "
    if extra[:1] in ".!?,;:":
        joiner = ""
    return f"{base}{joiner}{extra}".strip()


def remainder_after(partial: str, joined: str) -> str:
    """Return only the new text the second turn should show."""
    base = (partial or "").rstrip()
    full = (joined or "").strip()
    if not full or full == base:
        return ""
    if full.startswith(base):
        return full[len(base):].strip()
    return full


def continuation_budget(current_cap: Optional[int]) -> int:
    """Give the finish turn enough room to complete the cut-off thought."""
    try:
        cap = int(current_cap or 0)
    except (TypeError, ValueError):
        cap = 0
    return max(cap, 900)


async def finish_truncated_reply(
    partial: str,
    user_text: str,
    generate,
    *,
    system_prompt: str,
    temperature: float = 0.7,
    max_tokens: Optional[int] = None,
    history_messages=None,
    session_stick_key: Optional[str] = None,
    odpe_signal: Optional[str] = None,
) -> tuple:
    """Generate the unseen remainder. Returns (joined, remainder, provider)."""
    current = (partial or "").strip()
    provider = ""
    if not reply_looks_truncated(current) or generate is None:
        return current, "", provider
    budget = continuation_budget(max_tokens)
    for _ in range(2):
        if not reply_looks_truncated(current):
            break
        try:
            extra, provider = await generate(
                system_prompt,
                continuation_user_message(current, user_text),
                odpe_signal=odpe_signal,
                temperature=temperature,
                max_tokens=budget,
                domain="clinical",
                history_messages=history_messages,
                session_stick_key=session_stick_key,
            )
        except Exception:
            break
        joined = merge_continuation(current, extra or "")
        if joined == current:
            break
        current = joined
    remainder = remainder_after(partial, current)
    return current, remainder, provider
