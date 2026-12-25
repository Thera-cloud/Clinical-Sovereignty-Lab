"""Daily turn cap for an AI dependent.

Sessions are not scripted. This cap only stops the two AIs from continuing
after the day's turns are used, so they cannot talk until the token pool is
gone. The Head of Household can raise the cap. They cannot remove it.

The 15-turns-a-minute limit stays in the bridge ConnectionRateLimiter
(AI_RATE_LIMIT_MAX). This module does not replace that limiter.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from app.services.ai_dependent_tokens import (
    enabled,
    is_ai_dependent_profile,
    as_profile,
)

logger = logging.getLogger(__name__)

PER_MINUTE_TURN_LIMIT = 15
DEFAULT_DAILY_TURNS = 80
MAX_DAILY_TURNS = 2000

LIMIT_KEY = "ai_daily_turn_limit"
USED_KEY = "ai_daily_turns_used"
DAY_KEY = "ai_daily_turns_on"


def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def resolve_daily_limit(raw: Any) -> int:
    profile = as_profile(raw)
    limit = _int(profile.get(LIMIT_KEY), DEFAULT_DAILY_TURNS)
    if limit < 1:
        limit = DEFAULT_DAILY_TURNS
    if limit > MAX_DAILY_TURNS:
        limit = MAX_DAILY_TURNS
    return limit


def raise_daily_limit(requested: Any) -> int:
    """Accept a Head of Household limit. Reject unlimited and anything above the ceiling."""
    if isinstance(requested, bool) or requested is None:
        raise ValueError("daily turn limit is required")
    try:
        limit = int(requested)
    except (TypeError, ValueError) as exc:
        raise ValueError("daily turn limit must be a whole number") from exc
    if limit < 1:
        raise ValueError("the daily turn limit cannot be removed")
    if limit > MAX_DAILY_TURNS:
        raise ValueError(f"daily turn limit cannot exceed {MAX_DAILY_TURNS}")
    return limit


def _profile_blob(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            import json

            parsed = json.loads(raw)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return raw if isinstance(raw, dict) else {}


def merge_day_count(
    db_used: Any,
    db_day: Any,
    mem_used: Any,
    mem_day: Any,
    today: str,
) -> int:
    """Keep the higher same-day count so a stale cache cannot rewind the day."""
    db_n = _int(db_used) if str(db_day or "") == today else 0
    mem_n = _int(mem_used) if str(mem_day or "") == today else 0
    return max(db_n, mem_n)


def _stamp(raw: dict, limit: int, used: int, day: str) -> None:
    raw[LIMIT_KEY] = limit
    raw[USED_KEY] = used
    raw[DAY_KEY] = day
    nested = raw.get("profile_data")
    if isinstance(nested, dict):
        nested[LIMIT_KEY] = limit
        nested[USED_KEY] = used
        nested[DAY_KEY] = day


def cadence_view(raw: Any, today: Optional[str] = None) -> dict:
    profile = as_profile(raw)
    day = today or today_utc()
    used = _int(profile.get(USED_KEY))
    if str(profile.get(DAY_KEY) or "") != day:
        used = 0
    limit = resolve_daily_limit(profile)
    return {
        "daily_turn_limit": limit,
        "daily_turns_used": used,
        "daily_turns_on": day,
        "per_minute_limit": PER_MINUTE_TURN_LIMIT,
        "turns_remaining_today": max(0, limit - used),
    }


def stop_message(used: int, limit: int) -> str:
    return (
        f"We have used today's {limit} turns ({used} of {limit}). "
        "We can talk again tomorrow, or your Head of Household can raise the daily limit. "
        f"The {PER_MINUTE_TURN_LIMIT}-turns-a-minute limit still applies. "
        "I will not add tokens."
    )


def evaluate_turn(raw: Any, today: Optional[str] = None) -> Optional[str]:
    """Count one turn. Return Little Nate's stop line when the day is already full."""
    if not enabled() or not isinstance(raw, dict) or not is_ai_dependent_profile(raw):
        return None
    day = today or today_utc()
    profile = as_profile(raw)
    limit = resolve_daily_limit(profile)
    used = _int(profile.get(USED_KEY))
    if str(profile.get(DAY_KEY) or "") != day:
        used = 0
    if used >= limit:
        _stamp(raw, limit, used, day)
        return stop_message(used, limit)
    _stamp(raw, limit, used + 1, day)
    return None


async def refresh_cadence_from_db(db_pool, profile: Any) -> None:
    """Copy the stored day count onto the live profile before a turn is counted."""
    if not enabled() or db_pool is None or not isinstance(profile, dict):
        return
    if not is_ai_dependent_profile(profile):
        return
    merged = as_profile(profile)
    username = str(merged.get("username") or "")
    hardware = str(merged.get("hardware_id") or "")
    if not username and not hardware:
        return
    try:
        row = await db_pool.fetchrow(
            """
            SELECT profile_data FROM users
            WHERE username = $1 OR hardware_id = $2
            """,
            username or hardware,
            hardware or username,
        )
    except Exception as exc:
        logger.warning("ai dependent cadence refresh failed: %s", exc)
        return
    if not row:
        return
    data = _profile_blob(row["profile_data"])
    today = today_utc()
    used = merge_day_count(
        data.get(USED_KEY),
        data.get(DAY_KEY),
        merged.get(USED_KEY),
        merged.get(DAY_KEY),
        today,
    )
    limit = resolve_daily_limit({**merged, **data})
    if str(data.get(DAY_KEY) or "") == today or str(merged.get(DAY_KEY) or "") == today:
        _stamp(profile, limit, used, today)


async def persist_stamped_counters(db_pool, user_id: str, profile: Any) -> None:
    """Write the in-memory day count onto the user row. No-op until a turn is stamped."""
    if not enabled() or db_pool is None or not isinstance(profile, dict):
        return
    if not is_ai_dependent_profile(profile):
        return
    nested = profile.get("profile_data")
    stamped = DAY_KEY in profile or (isinstance(nested, dict) and DAY_KEY in nested)
    if not stamped:
        return
    merged = as_profile(profile)
    limit = resolve_daily_limit(merged)
    used = _int(merged.get(USED_KEY))
    day = str(merged.get(DAY_KEY) or "")
    if not day:
        return
    username = str(merged.get("username") or "")
    hardware = str(merged.get("hardware_id") or user_id or "")
    try:
        row = await db_pool.fetchrow(
            """
            SELECT profile_data FROM users
            WHERE username = $1 OR hardware_id = $2
            """,
            username or hardware,
            hardware or username,
        )
        data = _profile_blob(
            (row["profile_data"] if row is not None else None)
        )
        used = merge_day_count(
            data.get(USED_KEY),
            data.get(DAY_KEY),
            used,
            day,
            day,
        )
        _stamp(profile, limit, used, day)
        await db_pool.execute(
            """
            UPDATE users SET profile_data = jsonb_set(
                jsonb_set(
                    jsonb_set(
                        COALESCE(profile_data, '{}'::jsonb),
                        '{ai_daily_turn_limit}',
                        to_jsonb($1::int),
                        true
                    ),
                    '{ai_daily_turns_used}',
                    to_jsonb($2::int),
                    true
                ),
                '{ai_daily_turns_on}',
                to_jsonb($3::text),
                true
            )
            WHERE username = $4 OR hardware_id = $5
            """,
            limit,
            used,
            day,
            username or hardware,
            hardware or username,
        )
    except Exception as exc:
        logger.warning("ai dependent cadence persist failed: %s", exc)
