"""AI dependent create path. Never print or assert a profile or a secret."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import ai_dependent as ai
from app.services.ai_dependent import (
    AI_DEPENDENT_MONTHLY_TOKENS,
    REQUIRED_CONSENT_VERSION,
    VAULT_KEY,
    apply_monthly_refill,
    caller_secret_rejected,
    choose_username,
    coach_change_blocked,
    credential_replaced,
    hash_password,
    is_ai_dependent,
    login_blocked,
    monthly_refill_sql,
    plan_cancel,
    plan_create,
    reauth_confirms_stored_secret,
    request_is_ai_dependent,
    uses_free_human_slot,
    vault_is_hidden,
    vault_is_stored,
)
from app.services.family_token_payer import (
    overlay_family_token_balance,
    resolve_token_payer_hardware_id,
)
from app.websocket.feature_entitlement import resolve_feature_entitlement

ROOT = Path(__file__).resolve().parents[2]


def _enable(monkeypatch):
    monkeypatch.setenv("ENABLE_AI_DEPENDENT", "true")


def _household(plan="TOP_TIER", family_role="HEAD", role="CLIENT", **extra):
    owner = secrets.token_urlsafe(18)
    profile = {
        "role": role,
        "username": "headtest",
        "hardware_id": "HW_HEAD_TEST",
        "family_id": "FAM_TEST",
        "family_role": family_role,
        "subscription_plan": plan,
        "tier": plan,
        "consent_version": REQUIRED_CONSENT_VERSION,
        "assigned_coach": "OtherCoach",
        "assigned_coach_id": "COACH_OTHER_ID",
        "coach_id": "COACH_OTHER_ID",
        "timezone": "America/Detroit",
        "token_balance": 200_000,
    }
    profile.update(extra)
    registry = {
        "client_headtest": {
            "credentials": {"username": "headtest", "password": hash_password(owner)},
            "profile": profile,
        }
    }
    return registry, owner


def _create(monkeypatch, plan="TOP_TIER", family_role="HEAD", data=None, **extra):
    _enable(monkeypatch)
    registry, owner = _household(plan=plan, family_role=family_role, **extra)
    payload = {"consent_accepted": True, "ai_model": "claude"}
    if data:
        payload.update(data)
    ok, code, info = plan_create(registry, "HW_HEAD_TEST", payload)
    return registry, owner, ok, code, info


def _dependent(registry):
    for key, entry in registry.items():
        if key == "client_headtest" or not isinstance(entry, dict):
            continue
        profile = entry.get("profile") or {}
        if is_ai_dependent(profile):
            return key, entry
    return "", None


def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("ENABLE_AI_DEPENDENT", raising=False)
    registry, _owner = _household()
    ok, code, info = plan_create(registry, "HW_HEAD_TEST", {"consent_accepted": True})
    assert ok is False
    assert code == "AI_DEPENDENT_DISABLED"
    assert info == {}
    assert _dependent(registry)[1] is None


def test_create_claude_buddy_is_free_inner_chamber_coachn(monkeypatch):
    registry, owner, ok, code, info = _create(monkeypatch)
    assert ok is True
    assert code == "AI_DEPENDENT_CREATED"
    assert info.get("username") == "claude"
    assert info.get("name") == "Claude Buddy"
    assert info.get("ai_model") == "claude"
    assert "password" not in info
    assert "sealed" not in info
    _key, entry = _dependent(registry)
    profile = entry["profile"]
    hoh = registry["client_headtest"]["profile"]
    assert profile["token_balance"] == AI_DEPENDENT_MONTHLY_TOKENS
    assert profile["subscription_token_balance"] == AI_DEPENDENT_MONTHLY_TOKENS
    assert profile["purchased_token_balance"] == 0
    assert profile["monthly_cost_cents"] == 0
    assert profile["billing_exempt"] is True
    assert profile["assigned_coach"] == "CoachN"
    assert profile["coach_id"] == "COACH_COACHN_ID"
    assert profile["assigned_coach_id"] == "COACH_COACHN_ID"
    assert profile["ai_dependent"] is True
    assert profile["ai_model"] == "claude"
    assert profile.get("ai_link_renewed_at")
    assert ai.access_lapsed(profile) is False
    assert profile["family_role"] == "DEPENDENT"
    assert profile["tier"] == "DEPENDENT"
    assert profile["is_minor"] is False
    assert profile.get("dob") is None
    hidden = vault_is_hidden(hoh)
    stored = vault_is_stored(hoh, "claude")
    matched = reauth_confirms_stored_secret(
        hoh,
        registry["client_headtest"]["credentials"]["password"],
        "claude",
        owner,
        entry["credentials"]["password"],
    )
    ignored = caller_secret_rejected(
        hoh, "claude", secrets.token_urlsafe(18), entry["credentials"]["password"],
    )
    assert hidden is True
    assert stored is True
    assert matched is True
    assert ignored is True
    assert VAULT_KEY not in info


def test_rejects_ineligible_heads(monkeypatch):
    _enable(monkeypatch)
    cases = [
        ({"family_role": "SPOUSE"}, "NOT_HEAD"),
        ({"plan": "INNER_CHAMBER"}, "TIER_NOT_SOVEREIGN_CIRCLE"),
        ({"plan": "STANDARD"}, "TIER_NOT_SOVEREIGN_CIRCLE"),
        ({"plan": "THRESHOLD"}, "TIER_NOT_SOVEREIGN_CIRCLE"),
        ({"plan": "TRIAL"}, "TIER_NOT_SOVEREIGN_CIRCLE"),
        ({"plan": "COACH_ONLY"}, "TIER_NOT_SOVEREIGN_CIRCLE"),
        ({"role": "COACH", "family_role": "HEAD"}, "NOT_HEAD"),
        ({"role": "ADMIN"}, "NOT_HEAD"),
        ({"consent_version": "v0"}, "CONSENT_REQUIRED"),
    ]
    for override, expected in cases:
        plan = override.get("plan", "TOP_TIER")
        registry, _owner = _household(
            plan=plan,
            family_role=override.get("family_role", "HEAD"),
            role=override.get("role", "CLIENT"),
            consent_version=override.get("consent_version", REQUIRED_CONSENT_VERSION),
        )
        payload = {"consent_accepted": True, "ai_model": "claude"}
        ok, code, _info = plan_create(registry, "HW_HEAD_TEST", payload)
        assert ok is False
        assert code == expected
        assert _dependent(registry)[1] is None


def test_create_requires_explicit_consent(monkeypatch):
    registry, _owner, ok, code, _info = _create(monkeypatch, data={"consent_accepted": False})
    assert ok is False
    assert code == "CONSENT_REQUIRED"
    assert _dependent(registry)[1] is None


def test_second_active_link_rejected_and_names_stay_unique(monkeypatch):
    registry, _owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    again_ok, again_code, _again = plan_create(
        registry, "HW_HEAD_TEST", {"consent_accepted": True, "ai_model": "claude"},
    )
    assert again_ok is False
    assert again_code == "ALREADY_LINKED"
    taken = {"claude"}
    nxt = choose_username(taken, "claude")
    assert nxt == "claude_ai"
    assert choose_username({"claude", "claude_ai"}, "claude") == "claude_2"


def test_ai_skips_cap_and_free_human_slot(monkeypatch):
    registry, _owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    humans = []
    for i in range(5):
        humans.append({
            "profile": {
                "hardware_id": f"HW_HUMAN_{i}",
                "family_id": "FAM_TEST",
                "family_role": "DEPENDENT",
                "tier": "DEPENDENT",
            }
        })
    mixed = list(registry.values()) + humans
    cap = 0
    free = 0
    for entry in mixed:
        profile = entry["profile"]
        if profile.get("family_id") != "FAM_TEST":
            continue
        if profile.get("hardware_id") == "HW_HEAD_TEST":
            continue
        if not is_ai_dependent(profile):
            cap += 1
        if uses_free_human_slot(profile):
            free += 1
    assert cap == 5
    assert free == 5
    only_ai = [entry for entry in registry.values()]
    ai_free = sum(1 for entry in only_ai if uses_free_human_slot(entry["profile"]))
    assert ai_free == 0
    assert uses_free_human_slot({"family_role": "DEPENDENT", "tier": "DEPENDENT"}) is True


def test_own_pool_and_inner_chamber_band(monkeypatch):
    registry, _owner, ok, _code, info = _create(monkeypatch)
    assert ok is True
    _key, entry = _dependent(registry)
    profile = entry["profile"]
    payer = resolve_token_payer_hardware_id(registry, profile["hardware_id"], profile)
    assert payer == profile["hardware_id"]
    assert payer != "HW_HEAD_TEST"
    overlay_family_token_balance(profile, registry)
    assert profile["token_balance"] == AI_DEPENDENT_MONTHLY_TOKENS
    band, _own, _mx, head = resolve_feature_entitlement(profile, registry)
    assert band == "STANDARD"
    assert head is None
    human = {
        "role": "CLIENT",
        "username": "kid",
        "hardware_id": "HW_HUMAN",
        "family_id": "FAM_TEST",
        "family_role": "DEPENDENT",
        "tier": "DEPENDENT",
        "subscription_plan": "FAMILY_DEPENDENT",
    }
    human_band = resolve_feature_entitlement(human, registry)[0]
    assert human_band == "TOP_TIER"


def test_cancel_revokes_login_and_clears_vault(monkeypatch):
    registry, owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    _key, entry = _dependent(registry)
    before = entry["credentials"]["password"]
    hoh = registry["client_headtest"]["profile"]
    matched = reauth_confirms_stored_secret(
        hoh,
        registry["client_headtest"]["credentials"]["password"],
        "claude",
        owner,
        before,
    )
    assert matched is True
    cancel_ok, cancel_code, cancel_info = plan_cancel(
        registry, "HW_HEAD_TEST", {"ai_model": "claude"},
    )
    assert cancel_ok is True
    assert cancel_code == "AI_DEPENDENT_CANCELLED"
    assert "password" not in cancel_info
    replaced = credential_replaced(before, entry["credentials"]["password"])
    blocked = login_blocked(entry["profile"])
    hidden = vault_is_hidden(registry["client_headtest"]["profile"])
    stored = vault_is_stored(registry["client_headtest"]["profile"], "claude")
    assert replaced is True
    assert blocked is True
    assert ai.login_decision(entry["profile"], guardian_online=True) == "cancelled"
    assert hidden is True
    assert stored is False
    assert coach_change_blocked(entry["profile"]) is True


def test_relink_after_cancel_uses_next_username(monkeypatch):
    registry, _owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    plan_cancel(registry, "HW_HEAD_TEST", {"ai_model": "claude"})
    again_ok, _code, info = plan_create(
        registry, "HW_HEAD_TEST", {"consent_accepted": True, "ai_model": "claude"},
    )
    assert again_ok is True
    assert info.get("username") == "claude_ai"


def test_monthly_refill_keeps_purchased_tokens():
    active = {
        "ai_dependent": True,
        "ai_model": "claude",
        "ai_link_status": "active",
        "purchased_token_balance": 1_200,
        "subscription_token_balance": 10,
        "token_balance": 10,
        "token_usage_month": 40,
    }
    apply_monthly_refill(active)
    assert active["subscription_token_balance"] == AI_DEPENDENT_MONTHLY_TOKENS
    assert active["token_balance"] == AI_DEPENDENT_MONTHLY_TOKENS + 1_200
    assert active["token_usage_month"] == 0
    cancelled = {
        "ai_dependent": True,
        "ai_link_status": "cancelled",
        "account_status": "AI_LINK_CANCELLED",
        "purchased_token_balance": 50,
        "subscription_token_balance": 10,
        "token_balance": 10,
    }
    apply_monthly_refill(cancelled)
    assert cancelled["token_balance"] == 10
    sql = monthly_refill_sql().lower()
    assert "500000" in sql
    assert "::int" in sql
    assert "stripe" not in sql
    assert "checkout" not in sql
    assert "paymentintent" not in sql


def test_request_flag_ignores_human_create():
    assert request_is_ai_dependent({"username": "kid", "ai_dependent": False}) is False
    assert request_is_ai_dependent({"ai_model": "claude"}) is True
    assert request_is_ai_dependent({"ai_dependent": True}) is True


def test_sources_do_not_name_a_household_or_charge_card():
    service_paths = [
        ROOT / "backend/app/services/ai_dependent.py",
        ROOT / "backend/app/services/ai_dependent_bridge.py",
    ]
    for path in service_paths:
        text = path.read_text(encoding="utf-8").lower()
        assert "client1" not in text
        assert "stripe" not in text
        assert "paymentintent" not in text
    bridge = (ROOT / "backend/app/websocket/bridge_server.py").read_text(encoding="utf-8")
    assert "request_is_ai_dependent" in bridge
    assert "create_ai_dependent" in bridge
    assert "cancel_ai_dependent" in bridge
    assert "reveal_ai_dependent_credential" in bridge
    assert "AI_LINK_CANCELLED" in bridge
    assert "_public_profile" in bridge
    assert "AI_DEPENDENT_COACH_LOCKED" in bridge
    assert bridge.count("not is_ai_dependent") >= 2
    feature = (ROOT / "backend/app/websocket/feature_entitlement.py").read_text(encoding="utf-8")
    payer = (ROOT / "backend/app/services/family_token_payer.py").read_text(encoding="utf-8")
    billing = (ROOT / "backend/app/services/registration_finalize.py").read_text(encoding="utf-8")
    agent = (ROOT / "backend/app/services/token_usage_agent.py").read_text(encoding="utf-8")
    admin = (ROOT / "backend/app/routers/admin.py").read_text(encoding="utf-8")
    assert "is_ai_dependent" in feature
    assert "is_ai_dependent" in payer
    assert "AI_DEPENDENT_NOT_SQL" in billing
    assert "monthly_refill_sql" in agent
    assert "AI_DEPENDENT_COACH_LOCKED" in admin
    assert "lesson" not in (ROOT / "backend/app/services/ai_dependent.py").read_text(encoding="utf-8").lower()


def test_access_lapses_after_twenty_days(monkeypatch):
    registry, _owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    _key, entry = _dependent(registry)
    profile = entry["profile"]
    start = datetime.fromisoformat(profile["ai_link_renewed_at"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    assert ai.login_decision(profile, guardian_online=False, now=start) == "ok"
    inside = start + timedelta(days=20) - timedelta(seconds=1)
    outside = start + timedelta(days=20)
    assert ai.access_lapsed(profile, now=inside) is False
    assert ai.login_decision(profile, guardian_online=False, now=inside) == "ok"
    assert ai.access_lapsed(profile, now=outside) is True
    assert ai.login_decision(profile, guardian_online=False, now=outside) == "lapsed"
    assert ai.login_decision(profile, guardian_online=True, now=outside) == "renew"
    human = registry["client_headtest"]["profile"]
    assert ai.login_decision(human, guardian_online=False, now=outside) == "ok"
    assert "password" not in ai.LAPSE_MESSAGE.lower()
    assert "incorrect" not in ai.LAPSE_MESSAGE.lower()
    assert "lapsed" in ai.LAPSE_MESSAGE.lower()
    assert "Head of Household" in ai.LAPSE_MESSAGE


def test_joint_renewal_keeps_the_password(monkeypatch):
    registry, _owner, ok, _code, _info = _create(monkeypatch)
    assert ok is True
    _key, entry = _dependent(registry)
    before = entry["credentials"]["password"]
    profile = entry["profile"]
    start = datetime.fromisoformat(profile["ai_link_renewed_at"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    due = start + timedelta(days=20)
    decision = ai.login_decision(profile, guardian_online=True, now=due)
    if decision == "renew":
        ai.stamp_joint_login(profile, now=due)
    same = entry["credentials"]["password"] == before
    stamped = profile.get("ai_link_renewed_at") == due.isoformat()
    assert decision == "renew"
    assert same is True
    assert stamped is True
    assert credential_replaced(before, entry["credentials"]["password"]) is False


def test_bridge_refuses_lapsed_login_and_recover():
    bridge = (ROOT / "backend/app/websocket/bridge_server.py").read_text(encoding="utf-8")
    auth = bridge.split("def authenticate_user", 1)[1].split("\ndef ", 1)[0]
    assert auth.find("verify_password(") < auth.find("login_decision(")
    assert "AI_LINK_LAPSED" in auth
    assert "stamp_joint_login" in auth
    assert "recovery_refused" in bridge
    assert "send_lapsed" in bridge
    assert "end_if_lapsed" in bridge
    module = (ROOT / "backend/app/services/ai_dependent_bridge.py").read_text(encoding="utf-8")
    assert 'sys.modules.get("__main__")' in module
    recover = module.split("def recovery_refused", 1)[1].split("\ndef ", 1)[0]
    opened = module.split("def end_if_lapsed", 1)[1].split("\ndef ", 1)[0]
    assert "stamp_joint_login" not in recover
    assert "stamp_joint_login" not in opened
    assert "LAPSE_MESSAGE" in module
    assert "login_failed" not in module.split("async def _send_lapse", 1)[1].split("async def ", 1)[0]


def test_bridge_prefers_running_main_module(monkeypatch):
    import sys
    import types

    from app.services import ai_dependent_bridge as bridge_mod

    fake = types.ModuleType("__main__")
    fake.__file__ = "/app/app/websocket/bridge_server.py"
    fake.load_registry = lambda: {}
    fake.save_registry_async = lambda *a, **k: True
    monkeypatch.setitem(sys.modules, "__main__", fake)
    assert bridge_mod._bridge() is fake


def test_create_saves_through_running_main_module(monkeypatch, tmp_path):
    import asyncio
    import sys
    import types

    from app.services.ai_dependent_bridge import create_ai_dependent_for_guardian

    _enable(monkeypatch)
    registry, _owner = _household()
    saved = {}

    async def _save(data, changed_keys=None):
        saved["keys"] = list(changed_keys or [])
        saved["has_dependent"] = any(
            isinstance(entry, dict) and is_ai_dependent((entry.get("profile") or {}))
            for key, entry in data.items()
            if isinstance(key, str) and not key.startswith("_")
        )
        return True

    fake = types.ModuleType("__main__")
    fake.__file__ = "/app/app/websocket/bridge_server.py"
    fake.load_registry = lambda: registry
    fake.save_registry_async = _save
    fake.VAULT_ROOT = tmp_path
    fake.db_pool = None

    class _Metrics:
        def __init__(self, _root):
            pass

        def initialize_metrics(self, _profile):
            return None

    fake.MetricsEngine = _Metrics
    fake._mark_account_created = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "__main__", fake)

    ok, code, info = asyncio.run(
        create_ai_dependent_for_guardian(
            "HW_HEAD_TEST",
            {"consent_accepted": True, "ai_model": "claude"},
        )
    )
    assert ok is True
    assert code == "AI_DEPENDENT_CREATED"
    assert info.get("username") == "claude"
    assert "password" not in info
    assert saved.get("has_dependent") is True
    assert "client_claude" in saved.get("keys", [])
    assert "client_headtest" in saved.get("keys", [])


def test_coach_lock_accepts_json_profile():
    import json
    raw = json.dumps({"ai_dependent": True, "ai_model": "claude"})
    assert coach_change_blocked(raw) is True
    assert coach_change_blocked({"ai_dependent": False}) is False
