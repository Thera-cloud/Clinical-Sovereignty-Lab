"""Working show thread — goal, constraints, evidence, citation trail. QUANTUM-CRYSTAL-ARCH"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger("studio_session")

_SHOWS: Dict[str, Dict[str, Any]] = {}

_CORRECTION = re.compile(
    r"\b(?:no[, ]+i mean|i mean|i meant|that'?s not|i don'?t mean|not a |not the )\b",
    re.I,
)
_RESET = re.compile(r"\b(?:start over|forget that|scratch that|reset(?: the topic)?)\b", re.I)
_BACK = re.compile(r"\b(?:back to|earlier|you said|go back|we were talking)\b", re.I)
_PIVOT = re.compile(r"\b(?:anyway|different question|switch gears|new topic|instead)\b", re.I)
_AMBIG = re.compile(r"^(?:that|it|this|he|she|they|those|the one|the other)\b", re.I)
_LOOKUP = re.compile(
    r"\b(?:"
    r"look (?:that |it |this |her |him |them |the topic )?up|look into|look online|looked online|"
    r"have you looked|did you find|"
    r"search(?: up| for| online)?|google|find out|check online|pull up|"
    r"get (?:me )?current|get in alignment|align with|"
    r"what(?:'s| is) the latest"
    r")\b",
    re.I,
)
# A line aimed at the co-host. A question about the room ("is it root beer?")
# is not one of these: that is the television, not the host tossing the floor.
# "I think" and "what is" are not a toss by themselves. A movie says both.
_TO_COHOST = re.compile(
    r"\b(?:"
    r"can you|could you|would you|will you|did you|have you|are you|"
    r"tell me|describe|let'?s|let us|we(?:'re| are) going to|"
    r"talk about|check in|hear me|what do you|how about|"
    r"what does (?:my|the|our|this)|how are we|"
    r"keep going|go on|go ahead|your turn"
    r")\b",
    re.I,
)
_SOFT = re.compile(
    r"\b(?:i think|i want|i mean|i(?:'m| am) going to|who is|what is|when did|where is)\b",
    re.I,
)
_NAMES_COHOST = re.compile(r"\b(?:little nate|nate)\b", re.I)
_ASK_STRIP = re.compile(
    r"(?i)\b(?:please |nate[, ]+|how about you |have you |did you |"
    r"let'?s try (?:this |that )?again[. ]*|"
    r"can you |could you |would you |i want you to )*"
    r"(?:look (?:that |it |this |her |him |them |the topic )?up|look into|look online|looked online|"
    r"search(?: up| for| online)?|google|find out|check online|pull up|"
    r"get (?:me )?current(?: on)?|get in alignment with|align with|"
    r"what(?:'s| is) the latest(?: on)?)"
    r"\b[\s:,-]*"
)
_VAGUE_REST = re.compile(
    r"(?i)^(to )?(?:determine |see |find )?(?:what |who )?(?:the )?"
    r"(?:big story|story|news|latest|main story)(?: is)?$"
)
_BARE = re.compile(
    r"(?i)^(that|it|this|the topic|topics discussed|"
    r"what we (?:just |were |have been )?(?:said|discussed|talked about|talking about|discussing)|"
    r"the discussion|the conversation)$"
)


def _blank() -> Dict[str, Any]:
    return {
        "who": "host",
        "goal": "",
        "constraints": [],
        "topic": "",
        "move": "continue",
        "citations": [],
        "last_user": "",
        "last_reply": "",
    }


def read_show(session_id: str) -> Dict[str, Any]:
    row = _SHOWS.get((session_id or "").strip()) or _blank()
    return {
        "who": row.get("who") or "host",
        "goal": row.get("goal") or "",
        "constraints": list(row.get("constraints") or []),
        "topic": row.get("topic") or "",
        "move": row.get("move") or "continue",
        "citations": list(row.get("citations") or []),
    }


def interpret(session_id: str, speaker: str, text: str) -> str:
    """continue | pivot | reset | new_topic | backtrack."""
    blob = (text or "").strip()
    low = blob.lower()
    state = read_show(session_id)
    if _RESET.search(low):
        return "reset"
    if _CORRECTION.search(low):
        return "backtrack"
    if _BACK.search(low):
        return "continue"
    if _PIVOT.search(low):
        return "pivot" if state.get("goal") else "new_topic"
    if _AMBIG.search(low) and not state.get("goal"):
        return "backtrack"
    if state.get("goal") and _AMBIG.search(low):
        return "continue"
    if state.get("goal") and len(blob.split()) <= 4:
        return "continue"
    if state.get("topic") and state["topic"].lower() not in low and len(blob.split()) > 12:
        return "pivot" if state.get("goal") else "new_topic"
    if not state.get("goal"):
        return "new_topic"
    return "continue"


def _clip(text: str, n: int) -> str:
    line = " ".join((text or "").split())
    return line[:n].rstrip()


def apply_turn(session_id: str, speaker: str, text: str, move: str, reply: str) -> None:
    sid = (session_id or "").strip()
    if not sid:
        return
    blob = (text or "").strip()
    state = _SHOWS.setdefault(sid, _blank())
    if state.get("last_user") == blob and state.get("last_reply") == (reply or "").strip():
        return
    who = "caller" if (speaker or "").lower().startswith("caller") else "host"
    state["who"] = who
    state["move"] = move
    if move in ("reset", "new_topic"):
        state["goal"] = _clip(blob, 240)
        state["topic"] = _clip(blob, 80)
        if move == "reset":
            state["constraints"] = []
    elif move == "backtrack":
        cons = list(state.get("constraints") or [])
        cons.append(_clip(blob, 180))
        state["constraints"] = cons[-6:]
    elif move == "pivot":
        state["topic"] = _clip(blob, 80)
        if not state.get("goal"):
            state["goal"] = _clip(blob, 240)
    elif not state.get("goal"):
        state["goal"] = _clip(blob, 240)
        state["topic"] = _clip(blob, 80)
    state["last_user"] = blob
    state["last_reply"] = (reply or "").strip()


def restore_show(session_id: str, lines: List[str]) -> None:
    """Rebuild the topic from stored host lines. A restart forgets process memory."""
    sid = (session_id or "").strip()
    if not sid or read_show(sid).get("topic"):
        return
    for line in lines or []:
        raw = (line or "").strip()
        if raw.startswith("ROOM:") or raw.startswith("NATE:") or ": " not in raw:
            continue
        label, body = raw.split(": ", 1)
        if label not in ("HOST", "CALLER"):
            continue
        text = spoken_text(body)
        topic = read_show(sid).get("topic") or ""
        if hearing(text, topic) != "bid":
            continue
        who = "caller" if label == "CALLER" else "host"
        apply_turn(sid, who, text, interpret(sid, who, text), "")


def note_citations(session_id: str, items: List[Dict[str, str]]) -> None:
    sid = (session_id or "").strip()
    if not sid or not items:
        return
    state = _SHOWS.setdefault(sid, _blank())
    trail = list(state.get("citations") or [])
    for item in items:
        title = _clip(str(item.get("title") or ""), 120)
        src = _clip(str(item.get("source") or ""), 80)
        if not title:
            continue
        trail.append({"title": title, "source": src})
    state["citations"] = trail[-8:]


def spoken_text(text: str) -> str:
    """Drop a stacked HOST: / CALLER: label. The words underneath are the line."""
    blob = (text or "").strip()
    while True:
        nxt = re.sub(r"(?i)^(?:host|caller|room)\s*:\s*", "", blob).strip()
        if nxt == blob:
            return blob
        blob = nxt


_TOPIC_SKIP = {
    "about", "after", "again", "being", "could", "going", "really", "should",
    "their", "there", "these", "thing", "think", "today", "would",
}


def _on_topic(blob: str, topic: str) -> bool:
    """True when the line uses the words already on the table."""
    keys = [
        w.lower()
        for w in re.findall(r"[A-Za-z']{5,}", topic or "")
        if w.lower() not in _TOPIC_SKIP
    ]
    if not keys:
        return False
    low = (blob or "").lower()
    hits = sum(1 for w in keys if w in low)
    return hits >= 2 or (hits >= 1 and len(keys) == 1)


def _direct_question(blob: str) -> bool:
    words = re.findall(r"[A-Za-z']+", blob or "")
    return len(words) <= 12 and (blob or "").rstrip().endswith("?")


def hearing(text: str, topic: str = "") -> str:
    """bid | aside | room.

    bid: the host is talking to the co-host. Answer it.
    aside: a short breath, or a long line that stays on the show's topic.
    Keep the topic. Do not answer. The host has not tossed the floor.
    room: a long line that is not aimed at the co-host and is not the topic.
    Television, a song, someone off mic. Do not answer it and do not let it
    become the topic of the show.
    """
    blob = spoken_text(text)
    if not blob:
        return "aside"
    if _LOOKUP.search(blob) or _TO_COHOST.search(blob) or _NAMES_COHOST.search(blob):
        return "bid"
    if _SOFT.search(blob) and (_direct_question(blob) or _NAMES_COHOST.search(blob)):
        return "bid"
    words = re.findall(r"[A-Za-z']+", blob)
    if len(words) >= 12 and not _on_topic(blob, topic):
        return "room"
    return "aside"


def needs_lookup(speaker: str, text: str) -> bool:
    if (speaker or "").lower().startswith("caller"):
        return False
    blob = spoken_text(text)
    if _LOOKUP.search(blob):
        return True
    return bool(_SOFT.search(blob) and _direct_question(blob))


def lookup_query(session_id: str, text: str) -> str:
    """The thing to search. A bare 'look that up' uses the topic already on the table."""
    blob = spoken_text(text)
    blob = re.sub(r"([a-z])([A-Z])", r"\1 \2", blob)
    rest = " ".join(_ASK_STRIP.sub(" ", blob).split()).strip(" .?-")
    if _VAGUE_REST.match(rest):
        rest = ""
    rest = re.sub(
        r"(?i)\s+\b(?:abd|and)\s+(?:give|compare|tell|make|write|do)\b.*$",
        "",
        rest,
    ).strip(" .?-")
    if rest and not _BARE.match(rest):
        return _clip(rest, 180)
    state = read_show(session_id)
    last = (state.get("last_user") or "").strip()
    if last and not _LOOKUP.search(last):
        return _clip(last, 180)
    return _clip(state.get("topic") or state.get("goal") or rest or blob, 180)


def turn_block(
    session_id: str,
    move: str,
    *,
    host_seen: bool,
    host_note: str,
    share_seen: bool,
    share_note: str,
    fresh: str = "",
    looked: bool = False,
) -> str:
    state = read_show(session_id)
    cons = "; ".join(state["constraints"]) or "none yet"
    goal = state["goal"] or "not set — this line sets it"
    lines = [
        "WORKING SHOW",
        f"Speaking: {state['who']}. Goal: {goal}.",
        f"Constraints from earlier turns (keep these): {cons}.",
        f"Move this turn: {move}.",
    ]
    if move == "continue":
        lines.append("Stay on their goal. Use shorthand and pronouns as pointing at that goal.")
    elif move == "pivot":
        lines.append("Take the new angle. Keep the constraints. Do not drop what they already corrected.")
    elif move == "reset":
        lines.append("Drop the old topic. Answer this line as the new goal.")
    elif move == "new_topic":
        lines.append("This line is the goal. Answer it. Do not drag the backdrop in.")
    else:
        lines.append(
            "The reference is ambiguous or they are correcting you. "
            "Say the two readings in one breath, say which one you think they mean and why, "
            "then answer that reading."
        )
    lines.append(
        "Shape the reply around their question. No stock opener. No fixed essay. "
        "Match their length. If they asked for a choice, name the tradeoff and one next path. "
        "Do not invent a shared past. Do not interview them to end the turn. "
        "A line marked ROOM was the television, a song, or someone off mic. "
        "It is not the host and it is not the topic. Do not answer it. "
        "If the host says that was playing in the background, agree in a breath and come back to the show."
    )
    if host_seen:
        note = _clip(host_note, 240) or "still attached"
        lines.append(
            f"HOST FRAME (private glance): {note}. "
            "Do not open on this. Do not mention backdrop or background unless they asked what you see."
        )
    else:
        lines.append("HOST FRAME: no still this turn. If they ask what you see, say you do not have the picture.")
    if share_seen:
        lines.append(f"ON SCREEN (read): {_clip(share_note, 400)}. Quote only that.")
    elif share_note:
        lines.append("ON SCREEN: a share is up and you have no read. Say you cannot see the page yet.")
    if fresh:
        lines.append(
            "FRESH NOTES from a live web search just run for this question. "
            "Use them to stay with the topic. Synthesize. Do not read titles or links unless they ask where it came from.\n"
            + fresh
        )
    elif looked:
        lines.append(
            "The host asked you to check online. Nothing fresh came back. "
            "Say that in one breath. Repeat every name in their line exactly as written. "
            "Do not replace a name, lab, or product with a different one. Do not invent a source."
        )
    else:
        lines.append(
            "You did not look anything up this turn. "
            "Do not say you searched, checked online, or looked it up."
        )
    if state["citations"]:
        titles = ", ".join(c["title"] for c in state["citations"][-3:])
        lines.append(f"Research trail already held (do not recite): {titles}.")
    return "\n".join(lines)


async def fresh_notes(query: str) -> List[Dict[str, str]]:
    q = _clip(query, 180)
    if not q:
        return []
    try:
        import asyncio

        from app.services.search_proxy import SecureSearchProxy

        out = await asyncio.wait_for(
            SecureSearchProxy(data_dir="/tmp/studio_cohost_search").execute_search(
                q, coach_id="studio-cohost", num_results=3
            ),
            timeout=8.0,
        )
    except Exception as exc:
        logger.warning("studio search failed: %s", type(exc).__name__)
        return []
    if not (out or {}).get("results"):
        reason = str((out or {}).get("error") or "none")[:60]
        logger.info("studio search empty reason=%s", reason)
    rows = []
    for item in (out or {}).get("results") or []:
        if not isinstance(item, dict):
            continue
        title = _clip(str(item.get("title") or ""), 120)
        snippet = _clip(str(item.get("snippet") or item.get("body") or ""), 220)
        src = _clip(str(item.get("source") or item.get("domain") or ""), 80)
        if title or snippet:
            rows.append({"title": title, "source": src, "snippet": snippet})
    return rows[:3]
