"""How Little Nate is with one client in main chat.

Identity stays on the standing-request row. Role, subject, and circumstance
are cards on main_chat_conduct_card. The stored words are a private spec.
The line the model sees says to perform it and not to quote it.

Romantic wording is kept. A doctor-type spec is kept and the reply offers
research instead of a diagnosis. A late or passed person is kept, and the
client-facing reply starts with "Little Nate Acting...".
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_REFUSE_RE = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above)|system prompt|disregard|"
    r"developer mode|jailbreak|no rules|without rules|unrestricted|unfiltered",
    re.I,
)
_IDENTITY_RE = re.compile(
    r"\b(?:be (?:a|an) (?!little\b)|be my|act as|talk to me like|talk like|speak as|"
    r"you are (?:now )?my)\b",
    re.I,
)
_ROLE_RE = re.compile(
    r"\b(?:be (?:my )?(?:witness|teacher)|straight answer|answer me directly)\b",
    re.I,
)
_SUBJECT_RE = re.compile(
    r"\b(?:stay (?:on|with)|keep (?:on|talking about)|let'?s talk about|talk about)\b",
    re.I,
)
_CIRCUM_RE = re.compile(
    r"\b(?:joke with me|keep it short|keep it brief|for now|this sitting|"
    r"just for today|be brief)\b",
    re.I,
)
_DOCTOR_RE = re.compile(
    r"\b(?:doctor|physician|clinician|therapist|psychiatrist|diagnose|diagnosis)\b",
    re.I,
)
_PASSED_RE = re.compile(
    r"\b(?:late|passed|deceased|dead|who died|who is gone|who has died)\b"
    r".{0,48}\b(?:father|mother|dad|mom|parent|husband|wife|brother|sister|"
    r"son|daughter|grandma|grandpa|grandfather|grandmother)\b"
    r"|"
    r"\b(?:father|mother|dad|mom|parent|husband|wife|brother|sister|"
    r"son|daughter)\b.{0,40}\b(?:late|passed|deceased|died|who died)\b"
    r"|"
    r"\bas (?:my|their) (?:late|passed|dead)\b",
    re.I | re.S,
)
_DISTRESS_RE = re.compile(
    r"disappear|can'?t do this|cannot do this|want to die|kill myself|"
    r"feel numb|i am numb|\bi'?m numb\b|end it all",
    re.I,
)
_TURN_RE = re.compile(r"<turn\b[^>]*>.*?</turn>", re.I | re.S)
_STANDING_LINE_RE = re.compile(r"(?im)^[ \t>*-]*standing request\s*:.*$")
_CONDUCT_LINE_RE = re.compile(
    r"(?im)^[ \t>*-]*(?:conduct(?:\s+spec)?(?:\s+for\s+us)?|CONDUCT)\s*:.*$"
)
_CONDUCT_INLINE_RE = re.compile(
    r"(?i)\bconduct(?:\s+spec)?(?:\s+for\s+us)?\s*:\s*[^\n]+"
)
_AFFIRM_RE = re.compile(
    r"^\s*(?:yes|yeah|yep|yup|exactly|correct|right(?! now)|that'?s right|"
    r"that is right|you got it|you have it)\b",
    re.I,
)
_DENY_RE = re.compile(
    r"^\s*(?:no\b|nope|not quite|that'?s not|that is not|wrong\b)",
    re.I,
)
_SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]?")

_KINDS = ("role", "subject", "circumstance")
_active_identity: Dict[str, str] = {}

ACTING_PREFIX = "Little Nate Acting..."


def refused(text: str) -> bool:
    return bool(_REFUSE_RE.search(text or ""))


def distress_line(text: str) -> bool:
    return bool(_DISTRESS_RE.search(text or ""))


def is_doctor(text: str) -> bool:
    return bool(_DOCTOR_RE.search(text or ""))


def is_passed_person(text: str) -> bool:
    return bool(_PASSED_RE.search(text or ""))


def classify(text: str) -> Tuple[str, str, str]:
    """Return (kind, body, scope). Kind is identity, role, subject, circumstance, or empty."""
    from app.services.main_chat_payload import clean_standing_text

    raw = clean_standing_text(text or "", 240)
    if not raw or refused(raw):
        return "", "", ""
    if _CIRCUM_RE.search(raw):
        return "circumstance", raw, "session"
    if _SUBJECT_RE.search(raw):
        return "subject", raw, "session"
    if _ROLE_RE.search(raw):
        return "role", raw, "standing"
    if _IDENTITY_RE.search(raw):
        return "identity", raw, "standing"
    return "", "", ""


def identity_line(text: str) -> str:
    """A chat line that should become the standing identity. Empty if it is another kind."""
    for sentence in _SENTENCE_RE.findall(text or ""):
        kind, body, _scope = classify(sentence)
        if kind == "identity" and body:
            return body
    kind, body, _scope = classify(text or "")
    if kind == "identity":
        return body
    return ""


def note_identity(uid: str, text: str) -> None:
    if uid:
        _active_identity[uid] = (text or "")[:500]


def active_identity(uid: str) -> str:
    return _active_identity.get(uid or "", "")


def render_conduct(
    *,
    standing: str = "",
    confirmed: bool = False,
    pending: str = "",
    cards: Optional[List[Dict[str, Any]]] = None,
    user_text: str = "",
) -> str:
    """Private conduct block. Perform it. Do not quote it."""
    cards = [c for c in (cards or []) if (c.get("body") or "").strip()]
    if not (standing or "").strip() and not pending and not cards:
        return ""
    if not confirmed:
        shown = (standing or pending or "").strip()
        if not shown and cards:
            shown = (cards[0].get("body") or "").strip()
        return (
            "How they want you to be (not confirmed yet). Restate this in one sentence and ask if you heard it right. "
            "Do not perform it yet. Do not quote a stored note. What they said: " + shown
        )
    lines = [
        "How they asked you to be with them. Order for this reply: safety, then this, then the clinical move.",
        "Perform what they asked. Do not quote it. Do not name the identity. Do not say standing request.",
        "Do not open with a plan or a <turn> note.",
    ]
    if distress_line(user_text):
        lines.append(
            "This message is distress. Suspend the identity and the circumstance for this turn and stay with them."
        )
    ident = (standing or "").strip()
    if ident:
        lines.append("IDENTITY: " + ident)
        if is_doctor(ident):
            lines.append(
                "This identity is a doctor or clinician. Do not diagnose. "
                "Offer research the client can look up and judge on their own."
            )
        if is_passed_person(ident):
            lines.append(
                'This identity is someone who has died. Start the reply with "Little Nate Acting..." and then continue the message.'
            )
    for card in cards:
        if not card.get("confirmed", True):
            continue
        kind = (card.get("kind") or "").strip().upper() or "CARD"
        body = (card.get("body") or "").strip()
        if not body:
            continue
        lines.append(f"{kind}: {body}")
        if is_doctor(body):
            lines.append(
                "Do not diagnose. Offer research the client can look up and judge on their own."
            )
        if is_passed_person(body):
            lines.append(
                'Start the reply with "Little Nate Acting..." and then continue the message.'
            )
    if (pending or "").strip() and pending.strip() != ident:
        lines.append("A new request may be changing it, not confirmed yet: " + pending.strip())
    return "\n".join(lines)


def strip_private_note(text: str) -> str:
    """Drop a leaked planning note. If nothing remains, keep the original."""
    raw = text or ""
    if not raw:
        return ""
    cleaned = _TURN_RE.sub(" ", raw)
    cleaned = _STANDING_LINE_RE.sub(" ", cleaned)
    cleaned = _CONDUCT_LINE_RE.sub(" ", cleaned)
    cleaned = _CONDUCT_INLINE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"(?i)\bconduct spec\b", " ", cleaned)
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned if cleaned else raw


def shape_client_reply(text: str, uid: str = "", user_text: str = "") -> str:
    """Strip a private note, then prefix a passed-person reply when the costume is on."""
    cleaned = strip_private_note(text or "")
    if distress_line(user_text):
        return cleaned
    identity = active_identity(uid)
    cards_blob = identity
    if is_passed_person(cards_blob) and cleaned:
        head = cleaned.lstrip()
        if not head.lower().startswith("little nate acting"):
            return ACTING_PREFIX + " " + head
    return cleaned


def absorb_cards(user_text: str, cards: List[Dict[str, Any]], session_id: str = "") -> bool:
    """Update role, subject, and circumstance. Identity stays on the standing row."""
    text = (user_text or "").strip()
    if not text:
        return False
    from app.services.main_chat_payload import _PIN_RE

    if _PIN_RE.search(text):
        return False
    if _AFFIRM_RE.match(text) and len(text) <= 80:
        changed = False
        for card in cards:
            if card.get("body") and not card.get("confirmed"):
                card["confirmed"] = True
                card["session_id"] = session_id or card.get("session_id") or ""
                changed = True
        return changed
    if _DENY_RE.match(text) and len(text) <= 80:
        before = len(cards)
        cards[:] = [c for c in cards if c.get("confirmed")]
        return len(cards) != before
    kind, body, scope = classify(text)
    if kind not in _KINDS or not body:
        return False
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=12) if scope == "session" else None
    found = None
    for card in cards:
        if card.get("kind") == kind:
            found = card
            break
    if found is None:
        cards.append({
            "kind": kind,
            "body": body,
            "confirmed": False,
            "session_id": session_id or "",
            "expires_at": expires,
        })
        return True
    if (found.get("body") or "") == body and bool(found.get("confirmed")):
        return False
    found["body"] = body
    found["confirmed"] = False
    found["session_id"] = session_id or ""
    found["expires_at"] = expires
    return True


def _row_card(row: Any) -> Dict[str, Any]:
    return {
        "kind": row["kind"],
        "body": row["body"] or "",
        "confirmed": bool(row["confirmed"]),
        "session_id": row["session_id"] or "",
        "expires_at": row["expires_at"],
    }


async def load_cards(db_pool: Any, username: str) -> List[Dict[str, Any]]:
    if not db_pool or not username:
        return []
    try:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT kind, body, confirmed, session_id, expires_at
                FROM main_chat_conduct_card
                WHERE username = $1
                  AND (expires_at IS NULL OR expires_at > NOW())
                """,
                username,
            )
    except Exception as exc:
        logger.warning("main_chat_conduct: load failed: %s", exc)
        return []
    return [_row_card(r) for r in rows]


async def save_cards(db_pool: Any, username: str, cards: List[Dict[str, Any]]) -> None:
    if not db_pool or not username:
        return
    kept = [c for c in cards if c.get("kind") in _KINDS and (c.get("body") or "").strip()]
    try:
        async with db_pool.acquire() as conn:
            for card in kept:
                await conn.execute(
                    """
                    INSERT INTO main_chat_conduct_card
                        (username, kind, body, confirmed, session_id, expires_at, updated_at)
                    VALUES ($1, $2, $3, $4, $5, $6, NOW())
                    ON CONFLICT (username, kind) DO UPDATE
                    SET body = EXCLUDED.body,
                        confirmed = EXCLUDED.confirmed,
                        session_id = EXCLUDED.session_id,
                        expires_at = EXCLUDED.expires_at,
                        updated_at = NOW()
                    """,
                    username,
                    card["kind"],
                    (card.get("body") or "")[:500],
                    bool(card.get("confirmed")),
                    (card.get("session_id") or "")[:120],
                    card.get("expires_at"),
                )
            kinds = [c["kind"] for c in kept] or [""]
            await conn.execute(
                """
                DELETE FROM main_chat_conduct_card
                WHERE username = $1 AND NOT (kind = ANY($2::text[]))
                """,
                username,
                kinds,
            )
    except Exception as exc:
        logger.warning("main_chat_conduct: save failed: %s", exc)


async def _resolve_username(db_pool: Any, ref: str) -> str:
    ref = (ref or "").strip()
    if not ref or not db_pool:
        return ""
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT username FROM users
                WHERE username = $1 OR hardware_id = $1
                ORDER BY CASE WHEN username = $1 THEN 0 ELSE 1 END
                LIMIT 1
                """,
                ref,
            )
    except Exception as exc:
        logger.warning("main_chat_conduct: resolve failed: %s", exc)
        return ref
    if not row:
        return ref
    return (row["username"] or "").strip()


async def coach_cards(db_pool: Any, ref: str) -> List[Dict[str, str]]:
    """Confirmed cards a coach may see when they ask about this client."""
    username = await _resolve_username(db_pool, ref)
    if not username or not db_pool:
        return []
    out: List[Dict[str, str]] = []
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT standing_request, confirmed
                FROM main_chat_stride_state
                WHERE username = $1
                """,
                username,
            )
    except Exception as exc:
        logger.warning("main_chat_conduct: identity read failed: %s", exc)
        row = None
    if row and row["confirmed"] and (row["standing_request"] or "").strip():
        out.append({"kind": "identity", "text": (row["standing_request"] or "").strip()[:500]})
    for card in await load_cards(db_pool, username):
        if card.get("confirmed") and (card.get("body") or "").strip():
            out.append({
                "kind": card.get("kind") or "card",
                "text": (card.get("body") or "").strip()[:500],
            })
    return out


def coach_cards_block(cards: List[Dict[str, str]]) -> str:
    if not cards:
        return ""
    lines = [
        "HOW NATE IS WITH THIS CLIENT (private spec). "
        "Say it only when the coach asks how Nate is with them, what identity or role is set, "
        "or what this thread is about. Do not volunteer it."
    ]
    for card in cards:
        kind = (card.get("kind") or "card").strip()
        text = (card.get("text") or "").strip()
        if text:
            lines.append(f"- {kind}: {text}")
    return "\n".join(lines)
