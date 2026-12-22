"""Who the 03:15 UTC Thera-World journey image run includes.

ACTIVE and TRIAL_ACTIVE clients stay in the run. An AI dependent is stored
as FAMILY_PLAN_ACTIVE, so that account is included while its link is active.
A human family dependent with the same status stays out.

SSE_IMAGERY_GENERATION_ENABLED still decides whether any image is generated.
This module does not change that switch.

The Python predicate is the offline twin of the SQL. Keep them aligned.
"""

from __future__ import annotations

import json
from typing import Any, Mapping

_AI_FLAG_VALUES = frozenset({"true", "True", "1"})


def journey_panel_clients_sql() -> str:
    """Clients the daily journey-image query returns."""
    return (
        "SELECT hardware_id FROM users "
        "WHERE role = 'CLIENT' "
        "AND hardware_id IS NOT NULL AND hardware_id != '' "
        "AND ("
        "subscription_status IN ('ACTIVE', 'TRIAL_ACTIVE') "
        "OR ("
        "subscription_status = 'FAMILY_PLAN_ACTIVE' "
        "AND COALESCE(profile_data->>'ai_dependent', '') IN ('true', 'True', '1') "
        "AND LOWER(COALESCE(profile_data->>'ai_link_status', 'active')) = 'active' "
        "AND COALESCE(profile_data->>'account_status', 'ACTIVE') <> 'AI_LINK_CANCELLED'"
        "))"
    )


async def fetch_daily_journey_clients(conn) -> list:
    """Rows for the daily run. Each row exposes hardware_id."""
    return await conn.fetch(journey_panel_clients_sql())


def included_in_daily_journey_run(row: Mapping[str, Any]) -> bool:
    """True when this client row is in the daily journey-image audience."""
    if str(row.get("role") or "") != "CLIENT":
        return False
    if not str(row.get("hardware_id") or ""):
        return False
    status = str(row.get("subscription_status") or "")
    if status in ("ACTIVE", "TRIAL_ACTIVE"):
        return True
    if status != "FAMILY_PLAN_ACTIVE":
        return False
    profile = _profile(row.get("profile_data"))
    if not _ai_flag(profile.get("ai_dependent")):
        return False
    link = profile.get("ai_link_status")
    link_norm = "active" if link is None else str(link).strip().lower()
    if link_norm != "active":
        return False
    account = profile.get("account_status")
    account_norm = "ACTIVE" if account is None else str(account)
    return account_norm != "AI_LINK_CANCELLED"


def _profile(raw: Any) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _ai_flag(value: Any) -> bool:
    if value is True:
        return True
    if value is False or value is None:
        return False
    return str(value) in _AI_FLAG_VALUES
