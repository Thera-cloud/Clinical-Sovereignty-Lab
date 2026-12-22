"""Contextual conversation lessons for CoachN review.

A pending conversation lesson is the surrounding turns that explain why
something was said, not a 300-character client cut or a 200-character Nate cut.
Assembly is heuristic. Client words are not sent to a model to write the lesson.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Sequence

logger = logging.getLogger(__name__)

PRIOR_TURN_LIMIT = 3
_HISTORY_FETCH = 8


def _clean_turn(text: Any) -> str:
    return " ".join(str(text or "").split()).strip()


def _turn_pair(row: Any) -> Dict[str, str]:
    if isinstance(row, dict):
        user = row.get("user_text") or row.get("user") or row.get("text") or ""
        nate = row.get("ai_text") or row.get("nate_text") or row.get("nate") or ""
    else:
        user = row["user_text"] if "user_text" in row.keys() else ""
        nate = row["ai_text"] if "ai_text" in row.keys() else ""
    return {"user_text": _clean_turn(user), "ai_text": _clean_turn(nate)}


def _same_turn(left: str, right: str) -> bool:
    a, b = _clean_turn(left), _clean_turn(right)
    if not a or not b:
        return False
    return a == b or a.startswith(b) or b.startswith(a)


def assemble_contextual_lesson(
    prior_turns: Sequence[Any],
    user_text: str,
    nate_response: str = "",
    max_chars: Optional[int] = None,
) -> str:
    """Build a lesson from surrounding turns. Oldest prior turns drop first if needed."""
    from app.services.lesson_approval import MAX_LESSON_CHARS

    cap = int(max_chars or MAX_LESSON_CHARS)
    current_user = _clean_turn(user_text)
    current_nate = _clean_turn(nate_response)
    priors: List[Dict[str, str]] = []
    for row in prior_turns or ():
        pair = _turn_pair(row)
        if not pair["user_text"] and not pair["ai_text"]:
            continue
        if _same_turn(pair["user_text"], current_user):
            continue
        priors.append(pair)
    priors = priors[-PRIOR_TURN_LIMIT:]

    def _render(window: Sequence[Dict[str, str]]) -> str:
        lines: List[str] = []
        if window:
            lines.append(
                "Surrounding conversation, so the meaning of what followed is clear:"
            )
            for turn in window:
                if turn["user_text"]:
                    lines.append(f'The client said: "{turn["user_text"]}"')
                if turn["ai_text"]:
                    lines.append(f'Nate responded: "{turn["ai_text"]}"')
            lines.append("Then, in that context:")
        if current_user:
            lines.append(f'The client said: "{current_user}"')
        if current_nate:
            lines.append(f'Nate responded: "{current_nate}"')
        if window:
            lines.append(
                "The later words were said because of the turns above, not as an isolated line."
            )
        return "\n".join(lines).strip()

    window = list(priors)
    text = _render(window)
    while len(text) > cap and window:
        window.pop(0)
        text = _render(window)
    if len(text) > cap:
        # Keep whole sentences of the current turn rather than a mid-word cut.
        kept: List[str] = []
        size = 0
        for sentence in _split_sentences(text):
            extra = len(sentence) + (1 if kept else 0)
            if size + extra > cap:
                break
            kept.append(sentence)
            size += extra
        text = " ".join(kept).strip() or text[:cap].rsplit(" ", 1)[0]
    return text


def _split_sentences(text: str) -> List[str]:
    parts: List[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in ".!?":
            parts.append(buf.strip())
            buf = ""
    if buf.strip():
        parts.append(buf.strip())
    return parts


async def load_prior_turns(db_pool, hardware_id: str, current_user_text: str = "") -> List[Dict[str, str]]:
    """Recent conversation_history turns for this person. Empty on any read failure."""
    if not db_pool or not hardware_id:
        return []
    try:
        async with db_pool.acquire() as conn:
            ident = await conn.fetchrow(
                """
                SELECT username, hardware_id FROM users
                WHERE hardware_id = $1 OR username = $1 OR id::text = $1
                LIMIT 1
                """,
                hardware_id,
            )
            ids = [hardware_id]
            if ident:
                for key in ("username", "hardware_id"):
                    value = ident[key]
                    if value and value not in ids:
                        ids.append(value)
            fetch = getattr(conn, "fetch", None)
            if fetch is None:
                return []
            rows = await fetch(
                """
                SELECT user_text, ai_text
                FROM conversation_history
                WHERE user_id = ANY($1::text[])
                ORDER BY created_at DESC
                LIMIT $2
                """,
                ids,
                _HISTORY_FETCH,
            )
    except Exception as e:
        logger.debug("lesson context: prior turns unread: %s", type(e).__name__)
        return []
    turns = [_turn_pair(r) for r in reversed(list(rows or []))]
    if current_user_text:
        turns = [t for t in turns if not _same_turn(t["user_text"], current_user_text)]
    return turns[-PRIOR_TURN_LIMIT:]


async def _client_for_redaction(db_pool, hardware_id: str) -> Dict[str, str]:
    client = {"username": "", "hardware_id": hardware_id or "", "name": ""}
    if not db_pool or not hardware_id:
        return client
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT username, hardware_id, profile_data->>'name' AS name
                FROM users
                WHERE hardware_id = $1 OR username = $1 OR id::text = $1
                LIMIT 1
                """,
                hardware_id,
            )
        if row:
            client["username"] = row["username"] or ""
            client["hardware_id"] = row["hardware_id"] or hardware_id
            client["name"] = row["name"] or ""
    except Exception:
        pass
    return client


async def build_conversation_lesson(
    db_pool,
    hardware_id: str,
    user_text: str,
    nate_response: str = "",
    prior_turns: Optional[Sequence[Any]] = None,
    names: Optional[Iterable[str]] = None,
) -> str:
    """Contextual lesson text with names and contact details removed. No model call."""
    from app.services.lesson_approval import redact_draft, redact_known_details

    turns = list(prior_turns) if prior_turns is not None else await load_prior_turns(
        db_pool, hardware_id, user_text,
    )
    raw = assemble_contextual_lesson(turns, user_text, nate_response)
    client = await _client_for_redaction(db_pool, hardware_id)
    roster = list(names) if names is not None else []
    if names is None and db_pool:
        try:
            from app.services.lesson_approval import _load_names

            roster = list(await _load_names(db_pool))
        except Exception:
            roster = [client.get("name") or ""]
    try:
        cleaned = redact_draft(raw, client, roster)
    except Exception:
        cleaned = redact_known_details(raw, client, roster)
    return (cleaned or "").strip()


def approved_lesson_share_text(text: str) -> str:
    """Full approved lesson for recall and Night School synthesis. No 200-character cut."""
    from app.services.lesson_approval import MAX_LESSON_CHARS

    return (text or "")[:MAX_LESSON_CHARS]
