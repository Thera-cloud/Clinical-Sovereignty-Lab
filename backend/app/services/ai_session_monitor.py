"""Session monitor emails for an AI dependent and Little Nate.

Each email is only the event, the tokens left, and a signed link.
The summary and key points stay on the notice and open after sign-in.
A Little Nate chat ends on an explicit end, and also after a quiet period.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

logger = logging.getLogger(__name__)

COACH_USERNAME = "CoachN"
COACH_HARDWARE_ID = "COACH_COACHN_ID"
TOKEN_TTL_SECONDS = 7 * 24 * 3600
VIEWER_TTL_SECONDS = 8 * 3600
QUIET_SECONDS_DEFAULT = 20 * 60
POLL_SECONDS = 60
STAGGER_SECONDS = 37
TOKEN_WARN_DEFAULT = 50000
EXPIRY_WARN_HOURS_DEFAULT = 48
EXPIRY_COOLDOWN = timedelta(hours=24)

EVENT_LINES = {
    "session_started": "Session started",
    "session_ended": "Session ended",
    "tokens_and_time_lapsing": "Tokens and time are lapsing",
}
AUDIENCES = ("coach", "hoh")
_HEAD_ROLES = ("HEAD", "HOH", "HEAD_OF_HOUSEHOLD")


def _enabled() -> bool:
    return os.getenv("ENABLE_AI_SESSION_MONITOR", "true").lower() in ("1", "true", "yes")


def _secret() -> str:
    return (
        os.getenv("SESSION_ACTION_SECRET")
        or os.getenv("JWT_SECRET")
        or os.getenv("SECRET_KEY")
        or ""
    )


def _public_api_base() -> str:
    return os.getenv("PUBLIC_API_BASE", "https://api.sovereignsanctuary.net").rstrip("/")


def coach_portal_base() -> str:
    return os.getenv("COACH_PORTAL_BASE", "https://coach.sovereignsanctuary.net").rstrip("/")


def coach_portal_notice_url(token: str) -> str:
    """Original Coach Command sign-in, with the notice token kept on the query."""
    return f"{coach_portal_base()}/?ai_notice={quote(token or '', safe='')}"


def quiet_seconds() -> int:
    raw = os.getenv("AI_SESSION_QUIET_SECONDS", str(QUIET_SECONDS_DEFAULT))
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = QUIET_SECONDS_DEFAULT
    return max(60, value)


def token_warn_level() -> int:
    raw = os.getenv("AI_DEPENDENT_TOKEN_WARN", str(TOKEN_WARN_DEFAULT))
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return TOKEN_WARN_DEFAULT


def expiry_warn_hours() -> int:
    raw = os.getenv("AI_DEPENDENT_EXPIRY_WARN_HOURS", str(EXPIRY_WARN_HOURS_DEFAULT))
    try:
        return max(1, int(raw))
    except (TypeError, ValueError):
        return EXPIRY_WARN_HOURS_DEFAULT


def _b64(payload: Dict[str, Any]) -> bytes:
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def _sign(body: bytes) -> str:
    secret = _secret()
    if not secret:
        raise RuntimeError("session monitor secret missing")
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()[:32]


def _unsign(token: str) -> Optional[Dict[str, Any]]:
    secret = _secret()
    if not secret or not token or "." not in token:
        return None
    try:
        body, sig = token.rsplit(".", 1)
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, expected):
            return None
        padded = body + "=" * (-len(body) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded))
        if int(data.get("exp", 0)) < time.time():
            return None
        return data
    except Exception:
        return None


def make_monitor_token(notice_id: str, audience: str) -> str:
    """HMAC token. Same shape as session_approval.make_action_token."""
    if audience not in AUDIENCES:
        raise ValueError("audience")
    body = _b64({
        "nid": str(notice_id),
        "aud": audience,
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    })
    return f"{body.decode()}.{_sign(body)}"


def verify_monitor_token(token: str) -> Optional[Tuple[str, str]]:
    """Returns (notice_id, audience) or None."""
    data = _unsign(token)
    if not data:
        return None
    audience = data.get("aud", "")
    notice_id = str(data.get("nid", "") or "")
    if audience not in AUDIENCES or not notice_id:
        return None
    return notice_id, audience


def make_viewer_token(username: str, audience: str) -> str:
    if audience not in AUDIENCES or not username:
        raise ValueError("viewer")
    body = _b64({
        "sub": username,
        "aud": audience,
        "exp": int(time.time()) + VIEWER_TTL_SECONDS,
    })
    return f"{body.decode()}.{_sign(body)}"


def verify_viewer_token(token: str) -> Optional[Tuple[str, str]]:
    data = _unsign(token)
    if not data:
        return None
    audience = data.get("aud", "")
    username = str(data.get("sub", "") or "")
    if audience not in AUDIENCES or not username:
        return None
    return username, audience


def monitor_url(notice_id: str, audience: str) -> str:
    token = make_monitor_token(notice_id, audience)
    if audience == "coach":
        return coach_portal_notice_url(token)
    return f"{_public_api_base()}/api/ai-session-monitor/household?token={quote(token, safe='')}"


def build_monitor_email(event: str, tokens_left: int, link: str) -> Tuple[str, str]:
    """Subject and body. Only the event, tokens left, and the link."""
    if event not in EVENT_LINES:
        raise ValueError("unknown event")
    line = EVENT_LINES[event]
    tokens = int(tokens_left)
    if tokens < 0:
        tokens = 0
    url = (link or "").strip()
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("link required")
    body = f"{line}\nTokens left: {tokens}\n{url}\n"
    return line, body


def plan_session_transition(
    *,
    now: datetime,
    open_session: Optional[Dict[str, Any]],
    new_activity_at: Optional[datetime],
    quiet_seconds_value: int,
) -> str:
    """start, touch, end, or none. New talk wins over a quiet close."""
    if new_activity_at is not None:
        return "start" if open_session is None else "touch"
    if open_session is None:
        return "none"
    last = _as_utc(open_session.get("last_activity_at"))
    if last is None:
        return "end"
    if (now - last).total_seconds() >= quiet_seconds_value:
        return "end"
    return "none"


def access_is_lapsing(
    *,
    tokens_left: int,
    expires_at: Optional[datetime],
    now: datetime,
    token_warn: int,
    warn_hours: int,
) -> bool:
    if int(tokens_left) <= int(token_warn):
        return True
    if expires_at is None:
        return False
    return expires_at <= now + timedelta(hours=warn_hours)


def conversation_entries(turns: List[Dict[str, Any]], session_id: str = "") -> List[Dict[str, Any]]:
    """Coach Command conversation-log rows. One row per stored turn."""
    entries: List[Dict[str, Any]] = []
    for turn in turns or []:
        created = turn.get("created_at")
        if isinstance(created, datetime):
            stamp = created.astimezone(timezone.utc).isoformat()
        else:
            stamp = str(created or "")
        entries.append({
            "timestamp": stamp,
            "session_id": session_id or str(turn.get("session_id") or ""),
            "user": (turn.get("user_text") or turn.get("user") or "").strip(),
            "ai": (turn.get("ai_text") or turn.get("ai") or "").strip(),
        })
    return entries


def summarize_turns(turns: List[Dict[str, Any]], *, whose: str) -> Tuple[str, List[str]]:
    """Signed-in page only. Never passed into build_monitor_email."""
    if not turns:
        if whose == "prior":
            return "No prior conversation.", []
        return "No turns in this session.", []
    label = "Going into the talk" if whose == "prior" else "This talk"
    lines: List[str] = []
    points: List[str] = []
    for turn in turns:
        user = (turn.get("user_text") or "").strip()
        ai = (turn.get("ai_text") or "").strip()
        if user:
            points.append(_clip(user, 160))
            lines.append("Claude: " + _clip(user, 400))
        if ai:
            lines.append("Little Nate: " + _clip(ai, 400))
    return label + "\n" + "\n".join(lines), points[:12]


def summarize_expiration(tokens_left: int, expires_at: Optional[datetime]) -> Tuple[str, List[str]]:
    tokens = int(tokens_left)
    if expires_at is None:
        when = "Access time is lapsing."
    else:
        when = "Access lapses at " + expires_at.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") + "."
    summary = f"Tokens left: {tokens}. {when}"
    return summary, [f"Tokens left: {tokens}", when]


def verify_stored_password(password: str, stored_hash: str) -> bool:
    """salt:hash (bridge) or salt$hash (api_server). No plaintext fallback."""
    if not password or not stored_hash or not isinstance(stored_hash, str):
        return False
    separator = ":" if ":" in stored_hash else ("$" if "$" in stored_hash else "")
    if not separator:
        return False
    try:
        salt, hash_hex = stored_hash.split(separator, 1)
        if separator == ":" and (len(salt) != 32 or len(hash_hex) != 64):
            return False
        hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
        return hmac.compare_digest(hashed.hex(), hash_hex)
    except Exception:
        return False


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _as_utc(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _id_keys(dep: Dict[str, Any]) -> List[str]:
    keys = []
    for key in (dep.get("hardware_id"), dep.get("username")):
        text = (key or "").strip()
        if text and text not in keys:
            keys.append(text)
    return keys


def _rls() -> None:
    try:
        from app.services.rls_context import set_rls_admin
        set_rls_admin()
    except Exception as exc:
        logger.warning("ai_session_monitor: rls context skipped: %s", exc)


def _points(value: Any) -> List[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:
            return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


class PostgresAiSessionStore:
    def __init__(self, db_pool):
        self.db_pool = db_pool

    async def list_dependents(self) -> List[Dict[str, Any]]:
        if not self.db_pool:
            return []
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                rows = await conn.fetch(
                    """SELECT username,
                              COALESCE(hardware_id, '') AS hardware_id,
                              COALESCE(token_balance, 0) AS tokens_left,
                              COALESCE(NULLIF(profile_data->>'family_id', ''), family_id::text, '') AS family_id,
                              COALESCE(
                                NULLIF(profile_data->>'guardian_username', ''),
                                NULLIF(profile_data->>'head_of_household_username', ''),
                                NULLIF(profile_data->>'hoh_username', ''),
                                ''
                              ) AS hoh_hint,
                              NULLIF(profile_data->>'ai_access_expires_at', '') AS access_expires
                       FROM users
                       WHERE UPPER(role) = 'CLIENT'
                         AND LOWER(COALESCE(profile_data->>'ai_dependent', 'false'))
                             IN ('true', '1', 'yes')"""
                )
            out = []
            for row in rows or []:
                dep = await self._hydrate(dict(row))
                if dep:
                    out.append(dep)
            return out
        except Exception as exc:
            logger.warning("ai_session_monitor: list dependents failed: %s", exc)
            return []

    async def find_dependent(self, username_or_hw: str) -> Optional[Dict[str, Any]]:
        needle = (username_or_hw or "").strip()
        if not needle or not self.db_pool:
            return None
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT username,
                              COALESCE(hardware_id, '') AS hardware_id,
                              COALESCE(token_balance, 0) AS tokens_left,
                              COALESCE(NULLIF(profile_data->>'family_id', ''), family_id::text, '') AS family_id,
                              COALESCE(
                                NULLIF(profile_data->>'guardian_username', ''),
                                NULLIF(profile_data->>'head_of_household_username', ''),
                                NULLIF(profile_data->>'hoh_username', ''),
                                ''
                              ) AS hoh_hint,
                              NULLIF(profile_data->>'ai_access_expires_at', '') AS access_expires
                       FROM users
                       WHERE (username = $1 OR hardware_id = $1)
                         AND UPPER(role) = 'CLIENT'
                         AND LOWER(COALESCE(profile_data->>'ai_dependent', 'false'))
                             IN ('true', '1', 'yes')
                       LIMIT 1""",
                    needle,
                )
            if not row:
                return None
            return await self._hydrate(dict(row))
        except Exception as exc:
            logger.warning("ai_session_monitor: find dependent failed: %s", exc)
            return None

    async def _hydrate(self, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        username = row.get("username") or ""
        if not username:
            return None
        hoh_username, hoh_email = await self._resolve_hoh(
            username, row.get("hoh_hint") or "", row.get("family_id") or ""
        )
        return {
            "username": username,
            "hardware_id": row.get("hardware_id") or "",
            "tokens_left": int(row.get("tokens_left") or 0),
            "hoh_username": hoh_username,
            "hoh_email": hoh_email,
            "access_expires_at": _as_utc(row.get("access_expires")),
        }

    async def _resolve_hoh(self, dependent: str, hint: str, family_id: str) -> Tuple[str, str]:
        hint = (hint or "").strip()
        if hint and hint != dependent:
            contact = await self._contact(hint)
            if contact:
                return contact["username"], contact["email"]
        fam = (family_id or "").strip()
        if not fam or not self.db_pool:
            return "", ""
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT username,
                              COALESCE(profile_data->>'email', '') AS email
                       FROM users
                       WHERE (
                               profile_data->>'family_id' = $1
                               OR family_id::text = $1
                             )
                         AND UPPER(COALESCE(profile_data->>'family_role', '')) = ANY($2::text[])
                         AND username <> $3
                       ORDER BY username
                       LIMIT 1""",
                    fam,
                    list(_HEAD_ROLES),
                    dependent,
                )
            if not row:
                return "", ""
            return row["username"], row["email"] or ""
        except Exception as exc:
            logger.warning("ai_session_monitor: hoh lookup failed: %s", exc)
            return "", ""

    async def _contact(self, username: str) -> Optional[Dict[str, str]]:
        if not self.db_pool:
            return None
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT username,
                              COALESCE(profile_data->>'email', '') AS email
                       FROM users
                       WHERE username = $1
                       LIMIT 1""",
                    username,
                )
            if not row:
                return None
            return {"username": row["username"], "email": row["email"] or ""}
        except Exception as exc:
            logger.warning("ai_session_monitor: contact lookup failed: %s", exc)
            return None

    async def coach_contact(self) -> Dict[str, str]:
        if not self.db_pool:
            return {"username": COACH_USERNAME, "email": ""}
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT username,
                              COALESCE(profile_data->>'email', '') AS email
                       FROM users
                       WHERE username = $1 OR hardware_id = $2
                       ORDER BY CASE WHEN username = $1 THEN 0 ELSE 1 END
                       LIMIT 1""",
                    COACH_USERNAME,
                    COACH_HARDWARE_ID,
                )
            if not row:
                return {"username": COACH_USERNAME, "email": ""}
            return {"username": row["username"], "email": row["email"] or ""}
        except Exception as exc:
            logger.warning("ai_session_monitor: coach contact failed: %s", exc)
            return {"username": COACH_USERNAME, "email": ""}

    async def password_hash(self, username: str) -> str:
        if not self.db_pool or not username:
            return ""
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    "SELECT COALESCE(password_hash, '') AS password_hash FROM users WHERE username = $1 LIMIT 1",
                    username,
                )
            return (row["password_hash"] if row else "") or ""
        except Exception as exc:
            logger.warning("ai_session_monitor: password lookup failed: %s", exc)
            return ""

    async def ensure_cursor(self, username: str, id_keys: List[str]) -> Tuple[bool, int]:
        async with self.db_pool.acquire() as conn:
            _rls()
            row = await conn.fetchrow(
                "SELECT last_history_id FROM ai_session_cursors WHERE dependent_username = $1",
                username,
            )
            if row:
                return False, int(row["last_history_id"])
            max_id = await conn.fetchval(
                "SELECT COALESCE(MAX(id), 0) FROM conversation_history WHERE user_id = ANY($1::text[])",
                id_keys or [""],
            )
            inserted = await conn.fetchrow(
                """INSERT INTO ai_session_cursors (dependent_username, last_history_id)
                   VALUES ($1, $2)
                   ON CONFLICT (dependent_username) DO NOTHING
                   RETURNING last_history_id""",
                username,
                int(max_id or 0),
            )
            if inserted:
                return True, int(inserted["last_history_id"])
            row = await conn.fetchrow(
                "SELECT last_history_id FROM ai_session_cursors WHERE dependent_username = $1",
                username,
            )
            return False, int(row["last_history_id"] if row else 0)

    async def set_cursor(self, username: str, history_id: int) -> None:
        async with self.db_pool.acquire() as conn:
            _rls()
            await conn.execute(
                """INSERT INTO ai_session_cursors (dependent_username, last_history_id)
                   VALUES ($1, $2)
                   ON CONFLICT (dependent_username)
                   DO UPDATE SET last_history_id = EXCLUDED.last_history_id""",
                username,
                int(history_id),
            )

    async def turns_after(self, id_keys: List[str], after_id: int) -> List[Dict[str, Any]]:
        return await self._turns(
            """SELECT id, user_text, ai_text, created_at
               FROM conversation_history
               WHERE user_id = ANY($1::text[]) AND id > $2
               ORDER BY id ASC""",
            id_keys,
            int(after_id),
        )

    async def turns_up_to(self, id_keys: List[str], up_to_id: int, limit: int = 8) -> List[Dict[str, Any]]:
        rows = await self._turns(
            """SELECT id, user_text, ai_text, created_at
               FROM conversation_history
               WHERE user_id = ANY($1::text[]) AND id <= $2
               ORDER BY id DESC
               LIMIT $3""",
            id_keys,
            int(up_to_id),
            int(limit),
        )
        rows.reverse()
        return rows

    async def turns_between(self, id_keys: List[str], after_id: int, up_to_id: int) -> List[Dict[str, Any]]:
        return await self._turns(
            """SELECT id, user_text, ai_text, created_at
               FROM conversation_history
               WHERE user_id = ANY($1::text[]) AND id > $2 AND id <= $3
               ORDER BY id ASC""",
            id_keys,
            int(after_id),
            int(up_to_id),
        )

    async def _turns(self, sql: str, id_keys: List[str], *args) -> List[Dict[str, Any]]:
        if not self.db_pool:
            return []
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                rows = await conn.fetch(sql, id_keys or [""], *args)
            return [dict(row) for row in rows or []]
        except Exception as exc:
            logger.warning("ai_session_monitor: history read failed: %s", exc)
            return []

    async def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        if not session_id or not self.db_pool:
            return None
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT id, dependent_username, hoh_username, started_at, last_activity_at,
                              history_at_start, history_high_water, tokens_left_at_start, ended_at
                       FROM ai_chat_sessions
                       WHERE id = $1
                       LIMIT 1""",
                    session_id,
                )
            return dict(row) if row else None
        except Exception as exc:
            logger.warning("ai_session_monitor: session read failed: %s", exc)
            return None

    async def open_session(self, username: str) -> Optional[Dict[str, Any]]:
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT id, dependent_username, hoh_username, started_at, last_activity_at,
                              history_at_start, history_high_water, tokens_left_at_start
                       FROM ai_chat_sessions
                       WHERE dependent_username = $1 AND ended_at IS NULL
                       ORDER BY started_at DESC
                       LIMIT 1""",
                    username,
                )
            return dict(row) if row else None
        except Exception as exc:
            logger.warning("ai_session_monitor: open session read failed: %s", exc)
            return None

    async def delete_session(self, session_id: str) -> None:
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                await conn.execute("DELETE FROM ai_chat_sessions WHERE id = $1", session_id)
        except Exception as exc:
            logger.warning("ai_session_monitor: delete session failed: %s", exc)

    async def insert_session(self, row: Dict[str, Any]) -> None:
        async with self.db_pool.acquire() as conn:
            _rls()
            await conn.execute(
                """INSERT INTO ai_chat_sessions (
                       id, dependent_username, hoh_username, started_at, last_activity_at,
                       history_at_start, history_high_water, tokens_left_at_start, start_notified_at
                   ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                row["id"],
                row["dependent_username"],
                row.get("hoh_username") or "",
                row["started_at"],
                row["last_activity_at"],
                int(row["history_at_start"]),
                int(row["history_high_water"]),
                row.get("tokens_left_at_start"),
                row.get("start_notified_at"),
            )

    async def touch_session(self, session_id: str, last_activity: datetime, high_water: int) -> None:
        async with self.db_pool.acquire() as conn:
            _rls()
            await conn.execute(
                """UPDATE ai_chat_sessions
                   SET last_activity_at = $2,
                       history_high_water = GREATEST(history_high_water, $3)
                   WHERE id = $1 AND ended_at IS NULL""",
                session_id,
                last_activity,
                int(high_water),
            )

    async def close_session(self, session_id: str, ended_at: datetime, reason: str, tokens_left: int) -> None:
        async with self.db_pool.acquire() as conn:
            _rls()
            await conn.execute(
                """UPDATE ai_chat_sessions
                   SET ended_at = $2, end_reason = $3, tokens_left_at_end = $4, end_notified_at = $2
                   WHERE id = $1 AND ended_at IS NULL""",
                session_id,
                ended_at,
                reason,
                int(tokens_left),
            )

    async def insert_notice(self, row: Dict[str, Any]) -> None:
        async with self.db_pool.acquire() as conn:
            _rls()
            await conn.execute(
                """INSERT INTO ai_session_notices (
                       id, dependent_username, hoh_username, notice_type, session_id,
                       tokens_left, summary, key_points, created_at
                   ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9)""",
                row["id"],
                row["dependent_username"],
                row.get("hoh_username") or "",
                row["notice_type"],
                row.get("session_id"),
                row.get("tokens_left"),
                row.get("summary") or "",
                json.dumps(row.get("key_points") or []),
                row.get("created_at") or datetime.now(timezone.utc),
            )

    async def delete_notice(self, notice_id: str) -> None:
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                await conn.execute("DELETE FROM ai_session_notices WHERE id = $1", notice_id)
        except Exception as exc:
            logger.warning("ai_session_monitor: delete notice failed: %s", exc)

    async def get_notice(self, notice_id: str) -> Optional[Dict[str, Any]]:
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                row = await conn.fetchrow(
                    """SELECT id, dependent_username, hoh_username, notice_type, session_id,
                              tokens_left, summary, key_points, created_at
                       FROM ai_session_notices WHERE id = $1""",
                    notice_id,
                )
            if not row:
                return None
            data = dict(row)
            data["key_points"] = _points(data.get("key_points"))
            return data
        except Exception as exc:
            logger.warning("ai_session_monitor: notice read failed: %s", exc)
            return None

    async def last_notice_at(self, username: str, notice_type: str) -> Optional[datetime]:
        try:
            async with self.db_pool.acquire() as conn:
                _rls()
                value = await conn.fetchval(
                    """SELECT created_at FROM ai_session_notices
                       WHERE dependent_username = $1 AND notice_type = $2
                       ORDER BY created_at DESC LIMIT 1""",
                    username,
                    notice_type,
                )
            return _as_utc(value)
        except Exception as exc:
            logger.warning("ai_session_monitor: notice cooldown read failed: %s", exc)
            return None


class Notifier:
    def __init__(self, notification_system=None):
        self.notification_system = notification_system

    async def send(self, to_email: str, subject: str, body: str) -> bool:
        if not to_email or not self.notification_system:
            return False
        try:
            return bool(await self.notification_system._send_email(to_email, subject, body))
        except Exception as exc:
            logger.warning("ai_session_monitor: email send failed: %s", exc)
            return False


class AiSessionMonitor:
    def __init__(self, store, notifier=None, quiet_seconds_value: Optional[int] = None, now_fn=None):
        self.store = store
        self.notifier = notifier or Notifier()
        self.quiet_seconds_value = quiet_seconds_value if quiet_seconds_value is not None else quiet_seconds()
        self.now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._task = None
        self._running = False

    @classmethod
    def postgres(cls, db_pool, notification_system=None):
        return cls(PostgresAiSessionStore(db_pool), Notifier(notification_system))

    async def start(self):
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self):
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run_loop(self):
        await asyncio.sleep(STAGGER_SECONDS)
        while self._running:
            try:
                await self.cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("ai_session_monitor: cycle failed: %s", exc)
            await asyncio.sleep(POLL_SECONDS)

    def _now(self) -> datetime:
        now = self.now_fn()
        return _as_utc(now) or datetime.now(timezone.utc)

    async def cycle(self) -> List[Dict[str, Any]]:
        if not _enabled():
            return []
        now = self._now()
        sent: List[Dict[str, Any]] = []
        coach_email = ""
        try:
            contact = await self.store.coach_contact()
            coach_email = (contact or {}).get("email") or ""
        except Exception as exc:
            logger.warning("ai_session_monitor: coach email skipped: %s", exc)
        try:
            dependents = await self.store.list_dependents()
        except Exception as exc:
            logger.warning("ai_session_monitor: dependent list failed: %s", exc)
            return []
        for dep in dependents or []:
            dep["coach_email"] = coach_email
            try:
                sent.extend(await self.reconcile_dependent(dep, now))
            except Exception as exc:
                logger.warning("ai_session_monitor: reconcile failed for %s: %s", dep.get("username"), exc)
            try:
                sent.extend(await self.maybe_expiration(dep, now))
            except Exception as exc:
                logger.warning("ai_session_monitor: expiration check failed for %s: %s", dep.get("username"), exc)
        return sent

    async def reconcile_dependent(self, dep: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
        keys = _id_keys(dep)
        bootstrapped, cursor = await self.store.ensure_cursor(dep["username"], keys)
        if bootstrapped:
            return []
        new_turns = await self.store.turns_after(keys, cursor)
        open_session = await self.store.open_session(dep["username"])
        activity = _as_utc(new_turns[-1]["created_at"]) if new_turns else None
        action = plan_session_transition(
            now=now,
            open_session=open_session,
            new_activity_at=activity,
            quiet_seconds_value=self.quiet_seconds_value,
        )
        if action == "start":
            return [await self._start(dep, now, cursor, new_turns)]
        if action == "touch":
            await self.store.touch_session(open_session["id"], activity, int(new_turns[-1]["id"]))
            await self.store.set_cursor(dep["username"], int(new_turns[-1]["id"]))
            return []
        if action == "end":
            sent = await self._end(dep, open_session, now, "quiet")
            return [sent] if sent else []
        return []

    async def end_chat(self, username_or_hw: str, reason: str = "explicit") -> Dict[str, Any]:
        dep = await self.store.find_dependent(username_or_hw)
        if not dep:
            return {"status": "ok", "ended": False}
        try:
            contact = await self.store.coach_contact()
            dep["coach_email"] = (contact or {}).get("email") or ""
        except Exception as exc:
            logger.warning("ai_session_monitor: coach email on end failed: %s", exc)
            dep["coach_email"] = ""
        open_session = await self.store.open_session(dep["username"])
        if not open_session:
            return {"status": "ok", "ended": False}
        sent = await self._end(dep, open_session, self._now(), reason or "explicit")
        return {"status": "ok", "ended": bool(sent)}

    async def _start(self, dep, now, cursor, new_turns) -> Dict[str, Any]:
        keys = _id_keys(dep)
        prior = await self.store.turns_up_to(keys, cursor, limit=8) if cursor else []
        summary, points = summarize_turns(prior, whose="prior")
        activity = _as_utc(new_turns[-1]["created_at"]) or now
        session_id = str(uuid.uuid4())
        high = int(new_turns[-1]["id"])
        await self.store.insert_session({
            "id": session_id,
            "dependent_username": dep["username"],
            "hoh_username": dep.get("hoh_username") or "",
            "started_at": activity,
            "last_activity_at": activity,
            "history_at_start": int(cursor),
            "history_high_water": high,
            "tokens_left_at_start": int(dep.get("tokens_left") or 0),
            "start_notified_at": now,
        })
        await self.store.set_cursor(dep["username"], high)
        sent = await self._notify(
            dep,
            "session_started",
            int(dep.get("tokens_left") or 0),
            summary,
            points,
            session_id,
            now,
        )
        if not sent.get("kept"):
            await self.store.delete_session(session_id)
            await self.store.set_cursor(dep["username"], int(cursor))
        return sent

    async def _end(self, dep, open_session, now, reason: str) -> Optional[Dict[str, Any]]:
        keys = _id_keys(dep)
        turns = await self.store.turns_between(
            keys,
            int(open_session.get("history_at_start") or 0),
            int(open_session.get("history_high_water") or 0),
        )
        summary, points = summarize_turns(turns, whose="session")
        tokens = int(dep.get("tokens_left") or 0)
        sent = await self._notify(
            dep,
            "session_ended",
            tokens,
            summary,
            points,
            open_session["id"],
            now,
        )
        if sent.get("kept"):
            await self.store.close_session(open_session["id"], now, reason, tokens)
            return sent
        return None

    async def maybe_expiration(self, dep: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
        tokens = int(dep.get("tokens_left") or 0)
        expires = _as_utc(dep.get("access_expires_at"))
        if not access_is_lapsing(
            tokens_left=tokens,
            expires_at=expires,
            now=now,
            token_warn=token_warn_level(),
            warn_hours=expiry_warn_hours(),
        ):
            return []
        last = await self.store.last_notice_at(dep["username"], "tokens_and_time_lapsing")
        if last and now - last < EXPIRY_COOLDOWN:
            return []
        summary, points = summarize_expiration(tokens, expires)
        sent = await self._notify(dep, "tokens_and_time_lapsing", tokens, summary, points, None, now)
        return [sent]

    async def _notify(self, dep, event, tokens_left, summary, points, session_id, when: datetime) -> Dict[str, Any]:
        notice_id = str(uuid.uuid4())
        await self.store.insert_notice({
            "id": notice_id,
            "dependent_username": dep["username"],
            "hoh_username": dep.get("hoh_username") or "",
            "notice_type": event,
            "session_id": session_id,
            "tokens_left": int(tokens_left),
            "summary": summary,
            "key_points": points,
            "created_at": when,
        })
        deliveries = []
        any_ok = False
        for audience, addr in (
            ("coach", dep.get("coach_email") or ""),
            ("hoh", dep.get("hoh_email") or ""),
        ):
            if not addr:
                logger.warning("ai_session_monitor: no %s email for %s", audience, dep.get("username"))
                continue
            link = monitor_url(notice_id, audience)
            subject, body = build_monitor_email(event, tokens_left, link)
            if summary and summary in body:
                logger.error("ai_session_monitor: refused email that included the summary")
                continue
            ok = await self.notifier.send(addr, subject, body)
            any_ok = any_ok or bool(ok)
            deliveries.append({"to": addr, "audience": audience, "ok": bool(ok), "body": body, "subject": subject})
            logger.info(
                "ai_session_monitor: %s notice=%s audience=%s ok=%s",
                event, notice_id, audience, bool(ok),
            )
        if not any_ok:
            await self.store.delete_notice(notice_id)
        return {"event": event, "notice_id": notice_id, "deliveries": deliveries, "kept": any_ok}

    async def sign_in(self, token: str, audience: str, username: str, password: str) -> Optional[Dict[str, Any]]:
        notice = await self._notice_for_token(token, audience)
        if not notice:
            return None
        username = (username or "").strip()
        if not self._viewer_matches(username, audience, notice):
            return None
        stored = await self.store.password_hash(username)
        if not verify_stored_password(password or "", stored):
            return None
        return await self._page_with_conversations(notice)

    async def page_for_viewer(self, token: str, audience: str, username: str) -> Optional[Dict[str, Any]]:
        notice = await self._notice_for_token(token, audience)
        if not notice:
            return None
        if not self._viewer_matches((username or "").strip(), audience, notice):
            return None
        return await self._page_with_conversations(notice)

    async def page_for_signed_in_coach(self, token: str, username: str) -> Optional[Dict[str, Any]]:
        """Coach Command session already signed in. Notice token still required."""
        if (username or "").strip() != COACH_USERNAME:
            return None
        return await self.page_for_viewer(token, "coach", COACH_USERNAME)

    async def token_is_valid(self, token: str, audience: str) -> bool:
        return await self._notice_for_token(token, audience) is not None

    async def _notice_for_token(self, token: str, audience: str) -> Optional[Dict[str, Any]]:
        parsed = verify_monitor_token(token)
        if not parsed:
            return None
        notice_id, token_audience = parsed
        if token_audience != audience:
            return None
        return await self.store.get_notice(notice_id)

    def _viewer_matches(self, username: str, audience: str, notice: Dict[str, Any]) -> bool:
        if audience == "coach":
            return username == COACH_USERNAME
        if audience == "hoh":
            return bool(notice.get("hoh_username")) and username == notice.get("hoh_username")
        return False

    def _page(self, notice: Dict[str, Any]) -> Dict[str, Any]:
        event = notice.get("notice_type") or ""
        return {
            "event": EVENT_LINES.get(event, event),
            "tokens_left": int(notice.get("tokens_left") or 0),
            "summary": notice.get("summary") or "",
            "key_points": _points(notice.get("key_points")),
            "dependent_username": notice.get("dependent_username") or "",
            "conversations": [],
        }

    async def _page_with_conversations(self, notice: Dict[str, Any]) -> Dict[str, Any]:
        page = self._page(notice)
        page["conversations"] = await self._conversations_for_notice(notice)
        return page

    async def _conversations_for_notice(self, notice: Dict[str, Any]) -> List[Dict[str, Any]]:
        session_id = str(notice.get("session_id") or "")
        notice_type = notice.get("notice_type") or ""
        dependent = str(notice.get("dependent_username") or "")
        if not session_id or not dependent or notice_type == "tokens_and_time_lapsing":
            return []
        session = None
        getter = getattr(self.store, "get_session", None)
        if getter:
            session = await getter(session_id)
        if not session:
            return []
        dep = await self.store.find_dependent(dependent)
        keys = _id_keys(dep or {"username": dependent, "hardware_id": ""})
        start_id = int(session.get("history_at_start") or 0)
        high_id = int(session.get("history_high_water") or 0)
        if notice_type == "session_started":
            turns = await self.store.turns_up_to(keys, start_id, limit=8) if start_id else []
        else:
            turns = await self.store.turns_between(keys, start_id, high_id)
        return conversation_entries(turns, session_id)
