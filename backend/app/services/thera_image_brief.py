"""Theraworld images for Coach Command View Brief and the household view.

The creation note is written when the image is made. It names the conversation
themes, the landscape, and the archetype. Little Nate's later clinical summary
is a different field and is not this note.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

DETROIT = ZoneInfo("America/Detroit")
HOH_ROLES = {"HEAD", "HOH", "HEAD_OF_HOUSEHOLD"}
_RECENT_LIMIT = 4
_WEEK_LIMIT = 14
_PANEL_LIMIT = 20

_PANEL_SQL = """
SELECT panel_id::text AS panel_id,
       r2_url,
       biome,
       character_manifest,
       narrative_text,
       crystal_domains_used,
       generated_at,
       panel_type
  FROM sse_panel_log
 WHERE user_id = ANY($1::text[])
   AND COALESCE(panel_type, 'journey') IN ('journey', 'age_transition')
 ORDER BY generated_at DESC NULLS LAST
 LIMIT 20
"""

_TURN_SQL = """
SELECT created_at, user_text, ai_text
  FROM conversation_history
 WHERE user_id = ANY($1::text[])
   AND (
        LENGTH(COALESCE(user_text, '')) > 0
        OR LENGTH(COALESCE(ai_text, '')) > 0
   )
 ORDER BY created_at DESC
 LIMIT $2
"""

_CALLER_SQL = """
SELECT username, hardware_id, role, family_id::text AS family_id, profile_data
  FROM users
 WHERE deleted_at IS NULL
   AND (
        ($1 <> '' AND hardware_id = $1)
        OR ($2 <> '' AND username = $2)
   )
 ORDER BY CASE WHEN $1 <> '' AND hardware_id = $1 THEN 0 ELSE 1 END
 LIMIT 1
"""

_TARGET_SQL = """
SELECT username, hardware_id, role, family_id::text AS family_id, profile_data
  FROM users
 WHERE deleted_at IS NULL
   AND role = 'CLIENT'
   AND (hardware_id = $1 OR username = $1)
 LIMIT 1
"""

_CLIENT_SQL = """
SELECT username, hardware_id, role, profile_data
  FROM users
 WHERE deleted_at IS NULL
   AND role = 'CLIENT'
   AND (username = $1 OR hardware_id = $1)
 LIMIT 1
"""


class HouseholdViewDenied(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _labels(value: Any) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: List[str] = []
    for item in value:
        if isinstance(item, dict):
            text = item.get("name") or item.get("label") or item.get("theme") or ""
        else:
            text = item
        text = str(text or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _parse_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return {}
    return value if value is not None else {}


def _parse_profile(value: Any) -> Dict[str, Any]:
    parsed = _parse_json(value)
    return parsed if isinstance(parsed, dict) else {}


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    if row is None:
        return default
    try:
        if isinstance(row, dict):
            return row.get(key, default)
        return row[key]
    except Exception:
        return default


def _clip(text: Any, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: limit - 1].rstrip() + "…"


def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value or "").strip()


def _as_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def detroit_week_start(now: Optional[datetime] = None) -> datetime:
    """Monday 00:00 America/Detroit of the week that contains ``now``."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    local = current.astimezone(DETROIT)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start - timedelta(days=start.weekday())


def id_list(*values: Any) -> List[str]:
    out: List[str] = []
    for value in values:
        items = value if isinstance(value, (list, tuple)) else [value]
        for item in items:
            text = str(item or "").strip()
            if text and text not in out:
                out.append(text)
    return out


def profile_is_ai_dependent(profile: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(profile, dict):
        return False
    flag = profile.get("ai_dependent")
    if flag is True or str(flag).strip().lower() in {"true", "1", "yes"}:
        return True
    return bool(str(profile.get("ai_model") or "").strip())


def is_head_of_household(profile: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(profile, dict):
        return False
    role = str(profile.get("family_role") or "").strip().upper().replace(" ", "_").replace("-", "_")
    return role in HOH_ROLES


def family_key(column_value: Any, profile: Optional[Dict[str, Any]]) -> str:
    if column_value:
        return str(column_value).strip()
    if isinstance(profile, dict):
        return str(profile.get("family_id") or "").strip()
    return ""


def household_view_decision(
    caller_profile: Dict[str, Any],
    caller_family: str,
    target_profile: Dict[str, Any],
    target_family: str,
) -> Optional[str]:
    """None when the Head of Household may open this AI dependent. Else a reason."""
    if not is_head_of_household(caller_profile):
        return "not_head"
    if not caller_family or caller_family != target_family:
        return "not_household"
    if not profile_is_ai_dependent(target_profile):
        return "not_ai_dependent"
    return None


def compose_creation_note(
    *,
    themes: Any = None,
    domains: Any = None,
    biome_name: str = "",
    biome_description: str = "",
    archetype: str = "",
    character: str = "",
) -> str:
    """Plain note written at image creation. Not the later clinical summary."""
    theme_list = _labels(themes) or _labels(domains)
    if theme_list:
        theme_phrase = ", ".join(theme_list[:4])
    else:
        theme_phrase = "the themes Little Nate has saved from the conversations"
    land = (biome_name or "the landscape").replace("_", " ").strip() or "the landscape"
    desc = " ".join(str(biome_description or "").split())
    if len(desc) > 160:
        desc = desc[:157].rstrip() + "..."
    land_phrase = f"{land} ({desc})" if desc else land
    who = str(archetype or character or "the figure in the scene").strip() or "the figure in the scene"
    return (
        f"Created from conversations about {theme_phrase}. "
        f"Landscape: {land_phrase}. "
        f"Archetype: {who}."
    )


def note_from_panel(row: Any) -> Dict[str, str]:
    """Prefer the note stored with the image. Otherwise rebuild it from those fields."""
    stored = _parse_json(_row_get(row, "crystal_domains_used"))
    themes: List[str] = []
    domains: List[str] = []
    archetype = ""
    written = ""
    if isinstance(stored, dict):
        written = str(stored.get("creation_note") or "").strip()
        themes = _labels(stored.get("themes"))
        domains = _labels(stored.get("domains"))
        archetype = str(stored.get("archetype") or "").strip()
    elif isinstance(stored, list):
        domains = _labels(stored)
    character = str(_row_get(row, "character_manifest") or "").strip()
    biome = str(_row_get(row, "biome") or "").strip()
    if written:
        return {
            "creation_note": written,
            "creation_note_source": "written_at_creation",
            "archetype": archetype or character,
        }
    return {
        "creation_note": compose_creation_note(
            themes=themes,
            domains=domains,
            biome_name=biome,
            archetype=archetype,
            character=character,
        ),
        "creation_note_source": "reconstructed",
        "archetype": archetype or character,
    }


def empty_image_pack(now: Optional[datetime] = None) -> Dict[str, Any]:
    return {
        "most_recent": [],
        "this_week": [],
        "week_start": detroit_week_start(now).isoformat(),
    }


def _sign_url(url: str) -> str:
    if not url:
        return ""
    try:
        from app.sse.infrastructure.r2_storage import refresh_stored_url

        signed = refresh_stored_url(url)
        return signed or url
    except Exception as exc:
        logger.warning("thera image brief: resign skipped: %s", exc)
        return url


def panel_public_dict(row: Any, *, sign: Optional[Callable[[str], str]] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    signer = sign or _sign_url
    note = note_from_panel(row)
    url = str(_row_get(row, "r2_url") or "").strip()
    try:
        signed = signer(url) if url else ""
    except Exception as exc:
        logger.warning("thera image brief: signer failed: %s", exc)
        signed = url
    generated = _row_get(row, "generated_at")
    return {
        "panel_id": str(_row_get(row, "panel_id") or ""),
        "r2_url": signed or "",
        "generated_at": _iso(generated),
        "biome": str(_row_get(row, "biome") or ""),
        "character": str(_row_get(row, "character_manifest") or ""),
        "archetype": note.get("archetype") or "",
        "creation_note": note.get("creation_note") or "",
        "creation_note_source": note.get("creation_note_source") or "reconstructed",
        "panel_type": str(_row_get(row, "panel_type") or "journey"),
        "_generated_dt": _as_dt(generated),
    }


def split_panels(
    panels: List[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    recent_limit: int = _RECENT_LIMIT,
    week_limit: int = _WEEK_LIMIT,
) -> Dict[str, Any]:
    week_start = detroit_week_start(now)
    recent = []
    week = []
    for panel in panels:
        public = {k: v for k, v in panel.items() if not str(k).startswith("_")}
        if len(recent) < recent_limit:
            recent.append(public)
        generated = panel.get("_generated_dt")
        if generated is not None and generated >= week_start and len(week) < week_limit:
            week.append(public)
    return {
        "most_recent": recent,
        "this_week": week,
        "week_start": week_start.isoformat(),
    }


async def images_for_user_ids(
    conn: Any,
    user_ids: List[str],
    *,
    sign: Optional[Callable[[str], str]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    ids = id_list(user_ids)
    if not ids:
        return empty_image_pack(now)
    rows = await conn.fetch(_PANEL_SQL, ids)
    panels = [panel_public_dict(row, sign=sign, now=now) for row in (rows or [])]
    return split_panels(panels, now=now)


def _turn_dict(row: Any, clip: int) -> Dict[str, str]:
    return {
        "timestamp": _iso(_row_get(row, "created_at")),
        "user": _clip(_row_get(row, "user_text"), clip),
        "ai": _clip(_row_get(row, "ai_text"), clip),
    }


async def turns_for_user_ids(conn: Any, user_ids: List[str], limit: int = 40) -> List[Dict[str, str]]:
    ids = id_list(user_ids)
    if not ids:
        return []
    rows = await conn.fetch(_TURN_SQL, ids, max(1, min(int(limit), 40)))
    ordered = list(reversed(list(rows or [])))
    return [_turn_dict(row, 4000) for row in ordered]


def _note_line(panel: Dict[str, Any]) -> str:
    source = panel.get("creation_note_source")
    label = "Creation note"
    if source == "reconstructed":
        label = "Creation note (rebuilt from the landscape, figure, and themes saved with the image)"
    when = str(panel.get("generated_at") or "")[:16].replace("T", " ")
    land = str(panel.get("biome") or "").replace("_", " ")
    who = str(panel.get("archetype") or panel.get("character") or "")
    return (
        f"- {when} | landscape {land or 'unspecified'} | archetype {who or 'unspecified'}\n"
        f"  {label}: {panel.get('creation_note') or ''}"
    )


def format_discussion_block(
    client_name: str,
    turns: List[Dict[str, Any]],
    images: Optional[Dict[str, Any]],
    *,
    audience: str = "coach",
) -> str:
    name = (client_name or "This client").strip() or "This client"
    pack = images or {}
    recent = list(pack.get("most_recent") or [])
    week = list(pack.get("this_week") or [])
    seen = set()
    panels: List[Dict[str, Any]] = []
    for panel in recent + week:
        if not isinstance(panel, dict):
            continue
        key = str(panel.get("panel_id") or panel.get("r2_url") or id(panel))
        if key in seen:
            continue
        seen.add(key)
        panels.append(panel)
    if audience == "claude":
        header = (
            f"{name}'s conversations with Little Nate, and the notes on how each Theraworld image was created.\n\n"
            "Discuss this in the Claude app, outside Sovereign Sanctuary. "
            "The Head of Household chooses what to ask. This packet is only this AI dependent's record."
        )
    else:
        header = (
            "[THERAWORLD IMAGES AND CONVERSATIONS]\n"
            "The coach can discuss this client's Little Nate conversations and how each Theraworld image was created. "
            "Answer the question they ask. Do not script the client.\n"
            "A creation note is written when the image is made. It names the conversation themes, the landscape, "
            "and the archetype. Explain from that note. Do not invent a different creation story. "
            "A later clinical summary is not the creation note.\n"
            f"Client: {name}"
        )
    lines = [header, "", "Conversations"]
    shown_turns = list(turns or [])[-12:]
    if not shown_turns:
        lines.append("No conversation turns are stored yet.")
    for turn in shown_turns:
        if not isinstance(turn, dict):
            continue
        when = str(turn.get("timestamp") or "")[:16].replace("T", " ")
        user = _clip(turn.get("user") or turn.get("user_text"), 700)
        ai = _clip(turn.get("ai") or turn.get("ai_text"), 700)
        if user:
            lines.append(f"- {when} | Client: {user}")
        if ai:
            lines.append(f"  Little Nate: {ai}")
    lines.append("")
    lines.append("Theraworld images")
    if not panels:
        lines.append("No Theraworld images are stored yet.")
    for panel in panels[:18]:
        lines.append(_note_line(panel))
    text = "\n".join(lines).strip()
    if len(text) > 8000:
        return text[:7999].rstrip() + "…"
    return text


def format_images_from_brief(briefing: Dict[str, Any]) -> str:
    if not isinstance(briefing, dict):
        return ""
    client = briefing.get("client") if isinstance(briefing.get("client"), dict) else {}
    name = str(briefing.get("client_name") or client.get("name") or "This client")
    turns = briefing.get("recent_conversations") or []
    if not isinstance(turns, list):
        turns = []
    return format_discussion_block(name, turns, briefing.get("thera_images"), audience="coach")


async def load_coach_discussion_block(
    db_pool: Any,
    coach_profile: Dict[str, Any],
    client_ref: str,
    coach_username: str = "",
) -> str:
    """Server-side image and conversation context for an assigned client's coach chat."""
    role = str((coach_profile or {}).get("role") or "").upper()
    if role not in {"COACH", "ADMIN"}:
        return ""
    ref = (client_ref or "").strip()
    if not db_pool or not ref:
        return ""
    from app.services.coach_client_messenger import coach_may_view_client
    from app.services.rls_context import get_rls_context, set_rls_admin, set_rls_context

    prior = get_rls_context()
    set_rls_admin()
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(_CLIENT_SQL, ref)
        if not row:
            return ""
        profile = _parse_profile(_row_get(row, "profile_data"))
        allowed = await coach_may_view_client(db_pool, coach_profile, profile, coach_username)
        if not allowed:
            return ""
        ids = id_list(_row_get(row, "username"), _row_get(row, "hardware_id"), ref)
        async with db_pool.acquire() as conn:
            turns = await turns_for_user_ids(conn, ids, 12)
            images = await images_for_user_ids(conn, ids)
        name = str(profile.get("name") or _row_get(row, "username") or "This client")
        return format_discussion_block(name, turns, images, audience="coach")
    finally:
        set_rls_context(
            username=prior.get("username") or "",
            hardware_id=prior.get("hardware_id") or "",
            role=prior.get("role") or "",
        )


async def load_household_ai_view(db_pool: Any, caller: Dict[str, Any], member_ref: str) -> Dict[str, Any]:
    """Conversations and images for one AI dependent, readable by that household's head."""
    ref = (member_ref or "").strip()
    if not db_pool or not ref:
        raise HouseholdViewDenied(404, "No AI dependent in this household matches that member.")
    hw = str((caller or {}).get("hardware_id") or "").strip()
    uname = str((caller or {}).get("username") or "").strip()
    async with db_pool.acquire() as conn:
        caller_row = await conn.fetchrow(_CALLER_SQL, hw, uname)
    if not caller_row:
        raise HouseholdViewDenied(
            403, "Only the Head of Household can open an AI dependent's conversations."
        )
    caller_profile = _parse_profile(_row_get(caller_row, "profile_data"))
    if not caller_profile.get("family_role") and (caller or {}).get("family_role"):
        caller_profile["family_role"] = caller.get("family_role")
    caller_family = family_key(_row_get(caller_row, "family_id"), caller_profile)
    if not is_head_of_household(caller_profile):
        raise HouseholdViewDenied(
            403, "Only the Head of Household can open an AI dependent's conversations."
        )

    from app.services.rls_context import get_rls_context, set_rls_admin, set_rls_context

    prior = get_rls_context()
    set_rls_admin()
    try:
        async with db_pool.acquire() as conn:
            target = await conn.fetchrow(_TARGET_SQL, ref)
            if not target:
                raise HouseholdViewDenied(404, "No AI dependent in this household matches that member.")
            target_profile = _parse_profile(_row_get(target, "profile_data"))
            target_family = family_key(_row_get(target, "family_id"), target_profile)
            reason = household_view_decision(caller_profile, caller_family, target_profile, target_family)
            if reason:
                raise HouseholdViewDenied(404, "No AI dependent in this household matches that member.")
            ids = id_list(_row_get(target, "username"), _row_get(target, "hardware_id"), ref)
            turns = await turns_for_user_ids(conn, ids, 40)
            images = await images_for_user_ids(conn, ids)
        name = str(target_profile.get("name") or _row_get(target, "username") or "AI dependent")
        return {
            "status": "ok",
            "member": {
                "username": str(_row_get(target, "username") or ""),
                "name": name,
                "hardware_id": str(_row_get(target, "hardware_id") or ""),
                "ai_model": str(target_profile.get("ai_model") or ""),
            },
            "conversations": turns,
            "thera_images": images,
            "claude_discussion_text": format_discussion_block(name, turns, images, audience="claude"),
        }
    finally:
        set_rls_context(
            username=prior.get("username") or "",
            hardware_id=prior.get("hardware_id") or "",
            role=prior.get("role") or "",
        )
