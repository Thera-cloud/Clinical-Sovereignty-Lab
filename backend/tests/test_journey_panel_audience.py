"""Daily Thera-World image audience includes an active AI dependent.

The run still requires SSE_IMAGERY_GENERATION_ENABLED. Production compose
and .env.template keep that switch false.
"""

import asyncio
from pathlib import Path

from app.sse.journey_panel_audience import (
    fetch_daily_journey_clients,
    included_in_daily_journey_run,
    journey_panel_clients_sql,
)

_ROOT = Path(__file__).resolve().parents[2]

_AI = {
    "role": "CLIENT",
    "hardware_id": "CHILD_CLAUDE_ID",
    "subscription_status": "FAMILY_PLAN_ACTIVE",
    "profile_data": {
        "ai_dependent": True,
        "ai_model": "claude",
        "ai_link_status": "active",
        "account_status": "ACTIVE",
        "family_role": "DEPENDENT",
    },
}
_HUMAN_DEPENDENT = {
    "role": "CLIENT",
    "hardware_id": "CHILD_SAM_ID",
    "subscription_status": "FAMILY_PLAN_ACTIVE",
    "profile_data": {"family_role": "DEPENDENT"},
}
_CANCELLED = {
    "role": "CLIENT",
    "hardware_id": "CHILD_OLD_ID",
    "subscription_status": "FAMILY_PLAN_ACTIVE",
    "profile_data": {
        "ai_dependent": True,
        "ai_link_status": "cancelled",
        "account_status": "AI_LINK_CANCELLED",
    },
}
_ACTIVE = {
    "role": "CLIENT",
    "hardware_id": "CLIENT_ACTIVE_ID",
    "subscription_status": "ACTIVE",
    "profile_data": {},
}
_TRIAL = {
    "role": "CLIENT",
    "hardware_id": "CLIENT_TRIAL_ID",
    "subscription_status": "TRIAL_ACTIVE",
    "profile_data": {},
}


class _Conn:
    def __init__(self, users):
        self.users = users
        self.sql = ""

    async def fetch(self, sql):
        self.sql = sql
        needed = (
            "subscription_status IN ('ACTIVE', 'TRIAL_ACTIVE')",
            "subscription_status = 'FAMILY_PLAN_ACTIVE'",
            "profile_data->>'ai_dependent'",
        )
        if any(part not in sql for part in needed):
            return []
        return [row for row in self.users if included_in_daily_journey_run(row)]


def test_ai_dependent_is_selected_for_daily_journey_image():
    conn = _Conn([_AI, _HUMAN_DEPENDENT, _CANCELLED, _ACTIVE, _TRIAL])
    rows = asyncio.run(fetch_daily_journey_clients(conn))
    ids = [row["hardware_id"] for row in rows]

    assert "CHILD_CLAUDE_ID" in ids
    assert "CHILD_SAM_ID" not in ids
    assert "CHILD_OLD_ID" not in ids
    assert "CLIENT_ACTIVE_ID" in ids
    assert "CLIENT_TRIAL_ID" in ids
    assert conn.sql == journey_panel_clients_sql()


def test_daily_journey_run_calls_the_audience_query():
    src = (_ROOT / "backend" / "app" / "sse" / "layer0_orchestrator.py").read_text()
    start = src.index("async def _run_journey_panels")
    body = src[start:src.index("async def _run_age_up_check")]
    assert "fetch_daily_journey_clients" in body
    assert "IN ('ACTIVE','TRIAL_ACTIVE')" not in body


def test_production_imagery_switch_stays_off():
    compose = (_ROOT / "docker-compose.prod.yml").read_text()
    template = (_ROOT / ".env.template").read_text()
    assert "SSE_IMAGERY_GENERATION_ENABLED=${SSE_IMAGERY_GENERATION_ENABLED:-false}" in compose
    assert "SSE_IMAGERY_GENERATION_ENABLED=false" in template
