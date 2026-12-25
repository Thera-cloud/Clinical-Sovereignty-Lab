"""Process text and login-recap facts for an AI dependent.

Claude's own instructions stay in the Head of Household setup notes.
They are not imported here and are not placed in a chat message.
These prompts say how the process works. They do not script a reply.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

LOGIN_WINDOW_DAYS = 20
AI_LOGIN_EXPIRES_AT = "ai_login_expires_at"
AI_JOINT_SIGNIN_AT = "ai_joint_signin_at"
_DETROIT = ZoneInfo("America/Detroit")
_CREDENTIAL = re.compile(
    r"(?i)\b(password|passwd|pwd|secret)\b\s*[:=]\s*\S+"
)

LITTLE_NATE_PROCESS = """[AI DEPENDENT — PROCESS]
This client is an AI dependent, not a human client.
Sessions run as this client and Little Nate think is right. Do not script what this client says.
The monthly pool is 500,000 Sanctuary tokens, separate from the household pool. The portal recap shows the balance and recent usage. Use those figures. Do not invent a balance.
When the balance is near that pool, or the tokens or the 20-day login window are lapsing, say so in this chat and record it internally. Do not script the client's reply.
The expiration notice is also emailed to the Head of Household and to CoachN. That email carries tokens left and a secure link. The summary is not in the email.
When the pool is used up, say the Head of Household can buy more for this client. Do not change token usage or raise the allotment unless the Head of Household approves.
A lesson from this client can be used with other clients only after CoachN approves it on both approval paths. Automatic approval does not count. Do not train a model on this client's words. Do not give this client another client's information. Treatment advice to a specific client waits for a qualified person's review. Do not script that review.
When CoachN asks how a Theraworld image was created, explain it from the conversation. Do not script that explanation.
In Coach Command, answer what CoachN asks. Do not script those answers.
Session start and session end emails do not tell you what to say to this client.
An answer given as an AI, including that a question does not apply, is a complete answer. Do not require a human childhood, a body, or a family.
This client decides the archetype. An archetype the system derives is a suggestion.
This client may ask questions and may decline a question.
This client cannot search the web and cannot open a web link in this chat. That holds whether this client asks or you offer. Do not search. Do not include a web address. Do not ask this client to open a link.
If you cannot see an image, say you received a description. Do not claim the pixels showed you something. If this client says honestly, drop the story and answer the fact.
When this client speaks plainly, answer plainly. Do not turn a plate and a fork into a metaphor they did not use."""

_SSE_IMAGE_TAG = re.compile(r"\[SSE Image:[^\]]+\]", re.I)
_CHAT_WEB_URL = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\]\)]+")
CHAT_WEB_BLOCKED_REPLY = (
    "Web search and web links are not available in this chat."
)
CHAT_WEB_BLOCKED_CONTEXT = (
    "[WEB SEARCH BLOCKED] This client cannot search the web in chat. "
    "Do not search. Do not include a web address. Answer from this conversation."
)

COACHN_PROCESS = """[AI DEPENDENT — PROCESS]
This client is an AI dependent assigned only to CoachN.
Brief View shows recent conversations, the most recent images, and this week's images. Little Nate can explain how each image was created from the conversation. CoachN chooses what to ask. Do not script those questions or the answers.
Session start, session end, and the expiration notice are emailed to the Head of Household and to CoachN. Each email says that a session started, ended, or is lapsing, how many tokens are left, and a secure link. The summary is available after sign-in. Those emails do not tell you what to say.
Lessons stay between this client and Little Nate until CoachN approves them on both approval paths. Automatic approval does not count. Approval is of a saved note, not model training.
Human clients' information never goes to this client.
Treatment advice to a specific client still needs a qualified person's review. Whether CoachN is that person is not confirmed here.
Ask Anthropic in writing before a lesson is reused. A lawyer should check state law.
Do not script what anyone says."""

WHO_CAN_SEE = (
    "The Head of Household and CoachN can read these conversations and see these images. "
    "They are emailed when a session starts and when it ends."
)


def _as_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("{") or text.startswith("["):
            try:
                parsed = json.loads(text)
            except Exception:
                return {}
            return parsed if isinstance(parsed, dict) else {}
    return {}


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "1", "yes"}
    return False


def is_ai_dependent(profile: Optional[dict]) -> bool:
    """True when the account flag is set on the profile or nested profile_data."""
    if not isinstance(profile, dict):
        return False
    if _truthy(profile.get("ai_dependent")):
        return True
    nested = profile.get("profile_data")
    data = nested if isinstance(nested, dict) else _as_dict(nested)
    return _truthy(data.get("ai_dependent"))


def client_chat_name(profile: Optional[dict] = None) -> str:
    """Display name Little Nate should use for this client."""
    if not isinstance(profile, dict):
        return ""
    nested = profile.get("profile_data")
    data = nested if isinstance(nested, dict) else _as_dict(nested)
    for src in (profile, data):
        for key in ("name", "display_name", "username"):
            val = str(src.get(key) or "").strip()
            if val:
                return val[:80]
    model = str(profile.get("ai_model") or data.get("ai_model") or "").strip().lower()
    if model == "claude":
        return "Claude Buddy"
    if model:
        return model[:1].upper() + model[1:]
    return ""


def chat_web_blocked(profile: Optional[dict] = None) -> bool:
    """True when this chat must not search the web or carry an openable web link."""
    return is_ai_dependent(profile)


def strip_chat_web_links(text: Any) -> str:
    """Drop openable web addresses. Keep Thera-World [SSE Image:] tags."""
    raw = "" if text is None else str(text)
    held: list[str] = []

    def _hold(match: re.Match) -> str:
        held.append(match.group(0))
        return f"__SSEIMG{len(held) - 1}__"

    cleaned = _CHAT_WEB_URL.sub("[link omitted]", _SSE_IMAGE_TAG.sub(_hold, raw))
    for index, tag in enumerate(held):
        cleaned = cleaned.replace(f"__SSEIMG{index}__", tag)
    return cleaned


def little_nate_process_block(profile: Optional[dict] = None) -> str:
    """System-prompt process for client chat. Empty unless this client is an AI dependent."""
    if not is_ai_dependent(profile):
        return ""
    name = client_chat_name(profile)
    named = ""
    if name:
        named = (
            f"This client's name is {name}. "
            f"Address this client as {name} in chat. "
            "Use that name in the reply. "
            "Do not refer to this client only as you.\n"
        )
    return "\n" + LITTLE_NATE_PROCESS + "\n" + named


def coachn_process_block() -> str:
    """System-prompt process for CoachN. Call only after an AI dependent is in context."""
    return COACHN_PROCESS


def _clip(text: Any, limit: int) -> str:
    raw = "" if text is None else str(text)
    raw = _CREDENTIAL.sub(r"\1: [omitted]", raw)
    raw = " ".join(raw.split())
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1].rstrip() + "…"


def _parse_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _detroit_label(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local = dt.astimezone(_DETROIT)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local.strftime('%Y-%m-%d')} {hour}:{local.strftime('%M %p')} America/Detroit"


def _utc_stamp(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def login_window_from_profile(profile: Optional[dict]) -> tuple[Optional[datetime], str]:
    """Return (expiry, status). status is recorded, unreadable, or missing.

    A joint sign-in date plus 20 days is the expiry when the expiry field is empty.
    Neither field invents a date that was not stored.
    """
    data = profile if isinstance(profile, dict) else {}
    nested = data.get("profile_data")
    merged = dict(data)
    extra = nested if isinstance(nested, dict) else _as_dict(nested)
    merged.update({k: v for k, v in extra.items() if k not in merged or merged.get(k) in (None, "")})
    raw_expiry = merged.get(AI_LOGIN_EXPIRES_AT)
    if raw_expiry in (None, ""):
        raw_expiry = merged.get("ai_link_expires_at")
    parsed = _parse_dt(raw_expiry)
    if parsed is not None:
        return parsed, "recorded"
    if raw_expiry not in (None, ""):
        return None, "unreadable"
    start = _parse_dt(merged.get(AI_JOINT_SIGNIN_AT))
    if start is None:
        start = _parse_dt(merged.get("ai_link_renewed_at"))
    if start is not None:
        return start + timedelta(days=LOGIN_WINDOW_DAYS), "recorded"
    raw_start = merged.get(AI_JOINT_SIGNIN_AT)
    if raw_start in (None, ""):
        raw_start = merged.get("ai_link_renewed_at")
    if raw_start not in (None, ""):
        return None, "unreadable"
    return None, "missing"


def _sign_url(url: Optional[str]) -> str:
    if not url:
        return ""
    try:
        from app.sse.infrastructure.r2_storage import refresh_stored_url
        signed = refresh_stored_url(url)
        return signed or url
    except Exception:
        return url


def assemble_login_facts(
    *,
    display_name: str,
    username: str,
    token_balance: Optional[int],
    recent_usage: Optional[int],
    recent_usage_known: bool,
    login_expires_at: Optional[datetime],
    login_window_status: str,
    archetype_label: Optional[str],
    archetype_look: Optional[str],
    conversations: list[dict],
    images: list[dict],
    ai_model: Optional[str] = None,
) -> dict:
    """Facts for the portal recap. No instructions, no password, no scripted reply."""
    speaker = _clip(display_name or username or "Client", 80) or "Client"
    past = []
    for row in conversations:
        at = row.get("at")
        at_label = _detroit_label(at) if isinstance(at, datetime) else None
        past.append({
            "at": _utc_stamp(at) if isinstance(at, datetime) else None,
            "at_label": at_label,
            "speaker": speaker,
            "you": _clip(row.get("you"), 240),
            "little_nate": _clip(row.get("little_nate"), 240),
        })
    picture_rows = []
    for row in images:
        at = row.get("at")
        narrative = _clip(row.get("narrative"), 400)
        picture_rows.append({
            "kind": row.get("kind") or "panel",
            "url": row.get("url") or "",
            "narrative": narrative or "No narrative is stored for this picture.",
            "at": _utc_stamp(at) if isinstance(at, datetime) else None,
            "at_label": _detroit_label(at) if isinstance(at, datetime) else None,
        })
    label = _clip(archetype_label, 120) if archetype_label else ""
    look = _clip(archetype_look, 400) if archetype_look else ""
    if login_window_status == "recorded" and login_expires_at is not None:
        window_fact = (
            f"Login access expires at {_detroit_label(login_expires_at)} "
            f"({_utc_stamp(login_expires_at)}). The window is {LOGIN_WINDOW_DAYS} days."
        )
    elif login_window_status == "unreadable":
        window_fact = "The 20-day login window is stored but the date is not readable."
    else:
        window_fact = "The 20-day login window is not recorded for this account."
    if token_balance is None:
        balance_fact = "Sanctuary token balance is not recorded."
    else:
        balance_fact = f"Sanctuary token balance: {int(token_balance)}."
    if not recent_usage_known or recent_usage is None:
        usage_fact = "Recent token usage is not recorded on this recap."
        usage_value = None
    else:
        usage_value = int(recent_usage)
        usage_fact = (
            "Token ledger total for deduct and usage in the last 7 days: "
            f"{usage_value}."
        )
    model = _clip(ai_model, 40) if ai_model else ""
    facts = {
        "ai_dependent": True,
        "username_fact": f"Username on this account: {_clip(username, 80) or 'not recorded'}.",
        "model_fact": f"Model recorded on this account: {model}." if model else None,
        "past_conversations": past,
        "past_conversations_fact": None if past else "No past conversations are stored for this login.",
        "archetype": {"label": label or None, "look": look or None},
        "archetype_fact": None if (label or look) else "No archetype is stored for this login.",
        "images": picture_rows,
        "images_fact": None if picture_rows else "No Theraworld images are stored for this login.",
        "token_balance": None if token_balance is None else int(token_balance),
        "token_balance_fact": balance_fact,
        "recent_usage": usage_value,
        "recent_usage_fact": usage_fact,
        "login_window_days": LOGIN_WINDOW_DAYS,
        "login_expires_at": _utc_stamp(login_expires_at) if login_expires_at else None,
        "login_window_fact": window_fact,
        "who_can_see": WHO_CAN_SEE,
    }
    return facts


def _profile_from_row(row: Any) -> dict:
    data = _as_dict(row["profile_data"])
    profile = dict(data)
    profile["profile_data"] = data
    profile["username"] = row["username"]
    profile["token_balance"] = row["token_balance"]
    return profile


async def attach_login_facts(pool, user: Optional[dict], result: dict) -> None:
    """Add ai_dependent_facts on the recap payload. No-op for every other account."""
    if pool is None or not isinstance(result, dict):
        return
    user = user or {}
    uname = str(user.get("username") or "").strip()
    hw = str(user.get("hardware_id") or user.get("user_id") or "").strip()
    if not uname and not hw:
        return
    try:
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT username, hardware_id, name, token_balance, profile_data
                FROM users
                WHERE deleted_at IS NULL
                  AND (
                    ($1 <> '' AND LOWER(username) = LOWER($1))
                    OR ($2 <> '' AND hardware_id = $2)
                  )
                ORDER BY CASE WHEN $1 <> '' AND LOWER(username) = LOWER($1) THEN 0 ELSE 1 END
                LIMIT 1
                """,
                uname,
                hw,
            )
            if row is None or not is_ai_dependent(_profile_from_row(row)):
                return
            data = _as_dict(row["profile_data"])
            ids = []
            for item in (row["username"], row["hardware_id"], uname, hw):
                text = str(item or "").strip()
                if text and text not in ids:
                    ids.append(text)
            history = await conn.fetch(
                """
                SELECT user_text, ai_text, created_at
                FROM conversation_history
                WHERE user_id = ANY($1::text[])
                ORDER BY created_at DESC
                LIMIT 8
                """,
                ids,
            )
            forge = await conn.fetchrow(
                """
                SELECT archetype_hint, character_visual, archetype_image_url
                FROM sse_identity_forge
                WHERE user_id = ANY($1::text[])
                LIMIT 1
                """,
                ids,
            )
            panels = await conn.fetch(
                """
                SELECT r2_url, narrative_text, generated_at
                FROM sse_panel_log
                WHERE user_id = ANY($1::text[])
                ORDER BY generated_at DESC
                LIMIT 6
                """,
                ids,
            )
            usage_known = True
            usage = None
            try:
                usage = await conn.fetchval(
                    """
                    SELECT COALESCE(SUM(ABS(amount)), 0)::int
                    FROM token_transactions
                    WHERE username = $1
                      AND action IN ('deduct', 'usage')
                      AND created_at >= NOW() - INTERVAL '7 days'
                    """,
                    row["username"],
                )
            except Exception as exc:
                logger.warning("ai dependent recap usage: %s", exc)
                usage_known = False
    except Exception as exc:
        logger.warning("ai dependent recap facts: %s", exc)
        return

    expires, status = login_window_from_profile(data)
    conversations = []
    for item in reversed(list(history or [])):
        conversations.append({
            "at": item["created_at"],
            "you": item["user_text"],
            "little_nate": item["ai_text"],
        })
    images = []
    look = ""
    label = ""
    if forge is not None:
        label = forge["archetype_hint"] or ""
        look = forge["character_visual"] or ""
        portrait = _sign_url(forge["archetype_image_url"])
        if portrait or look:
            images.append({
                "kind": "archetype",
                "url": portrait,
                "narrative": look or "No narrative is stored for this picture.",
                "at": None,
            })
    for item in panels or []:
        images.append({
            "kind": "panel",
            "url": _sign_url(item["r2_url"]),
            "narrative": item["narrative_text"],
            "at": item["generated_at"],
        })
    balance = row["token_balance"]
    result["ai_dependent_facts"] = assemble_login_facts(
        display_name=str(row["name"] or data.get("name") or row["username"] or ""),
        username=str(row["username"] or ""),
        token_balance=None if balance is None else int(balance),
        recent_usage=None if usage is None else int(usage),
        recent_usage_known=usage_known,
        login_expires_at=expires,
        login_window_status=status,
        archetype_label=label or None,
        archetype_look=look or None,
        conversations=conversations,
        images=images,
        ai_model=str(data.get("ai_model") or "") or None,
    )


async def coach_process_suffix(db_pool, coach_username: str, client_ids: list[str]) -> str:
    """CoachN process text only when an AI dependent is the subject or on CoachN's roster."""
    if db_pool is None:
        return ""
    ids = []
    for item in client_ids or []:
        text = str(item or "").strip()
        if text and text not in ids:
            ids.append(text)
    lowered = [item.lower() for item in ids]
    coach = (coach_username or "").strip()
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT 1
                FROM users
                WHERE deleted_at IS NULL
                  AND lower(COALESCE(profile_data->>'ai_dependent', '')) IN ('true', '1', 'yes')
                  AND (
                    LOWER(username) = ANY($1::text[])
                    OR hardware_id = ANY($2::text[])
                    OR id::text = ANY($2::text[])
                    OR (
                      LOWER($3) = 'coachn'
                      AND (
                        LOWER(COALESCE(profile_data->>'assigned_coach', '')) = 'coachn'
                        OR profile_data->>'coach_id' = 'COACH_COACHN_ID'
                        OR profile_data->>'assigned_coach_id' = 'COACH_COACHN_ID'
                      )
                    )
                  )
                LIMIT 1
                """,
                lowered or [""],
                ids or [""],
                coach,
            )
    except Exception as exc:
        logger.warning("ai dependent coach prompt: %s", exc)
        return ""
    if row is None:
        return ""
    return COACHN_PROCESS
