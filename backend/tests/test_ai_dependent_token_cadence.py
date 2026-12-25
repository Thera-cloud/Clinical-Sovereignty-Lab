"""AI dependent token warnings, Head of Household purchases, and the daily cap."""

import sys
import types
from pathlib import Path

# These modules must load without app.services.__init__ (settings, numpy).
if "app.services" not in sys.modules:
    _app_dir = Path(__file__).resolve().parents[1] / "app"
    _app = sys.modules.get("app")
    if _app is None:
        _app = types.ModuleType("app")
        _app.__path__ = [str(_app_dir)]  # type: ignore[attr-defined]
        sys.modules["app"] = _app
    _svc = types.ModuleType("app.services")
    _svc.__path__ = [str(_app_dir / "services")]  # type: ignore[attr-defined]
    sys.modules["app.services"] = _svc
    setattr(_app, "services", _svc)

import pytest

from app.services.ai_dependent_cadence import (
    DAY_KEY,
    DEFAULT_DAILY_TURNS,
    LIMIT_KEY,
    MAX_DAILY_TURNS,
    PER_MINUTE_TURN_LIMIT,
    USED_KEY,
    evaluate_turn,
    merge_day_count,
    raise_daily_limit,
)
from app.services.ai_dependent_tokens import (
    BRIDGE_HARD_STOP,
    MONTHLY_ALLOTMENT,
    WARN_WHEN_REMAINING,
    approaching_message,
    authorize_hoh_purchase,
    balance_level,
    credit_purchased_only,
    exhausted_message,
    ledger_for_pack_purchase,
    login_recap,
    prompt_note,
    response_gate,
    self_purchase_blocked,
)

ROOT = Path(__file__).resolve().parents[2]
DAY = "2026-12-21"


def _dependent(**extra):
    profile = {
        "username": "claude_ai",
        "name": "Claude",
        "hardware_id": "CLIENT_CLAUDE_ID",
        "family_id": "fam-1",
        "family_role": "DEPENDENT",
        "guardian_id": "CLIENT_HOH_ID",
        "ai_dependent": True,
        "ai_link_status": "active",
        "token_balance": MONTHLY_ALLOTMENT,
        "subscription_token_balance": MONTHLY_ALLOTMENT,
        "purchased_token_balance": 0,
        "token_usage_today": 1200,
        "token_usage_month": 8000,
    }
    profile.update(extra)
    return profile


def _head():
    return {
        "username": "alex",
        "hardware_id": "CLIENT_HOH_ID",
        "family_id": "fam-1",
        "family_role": "HEAD",
        "ai_dependent": False,
    }


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv("ENABLE_AI_DEPENDENT", "true")


def test_bridge_minute_limit_and_hard_stop_unchanged():
    bridge = (ROOT / "backend/app/websocket/bridge_server.py").read_text()
    assert "AI_RATE_LIMIT_MAX = 15" in bridge
    assert BRIDGE_HARD_STOP in bridge
    assert PER_MINUTE_TURN_LIMIT == 15


def test_new_modules_do_not_edit_pull_request_three_files():
    forbidden = ("bridge_server", "family_token_payer", "feature_entitlement")
    for name in (
        "ai_dependent_tokens.py",
        "ai_dependent_cadence.py",
        "ai_dependent_portal_api.py",
    ):
        text = (ROOT / "backend/app" / ("services" if name != "ai_dependent_portal_api.py" else "routers") / name).read_text()
        for token in forbidden:
            assert token not in text


def test_warning_levels_and_copy():
    assert balance_level(MONTHLY_ALLOTMENT) == "ok"
    assert balance_level(WARN_WHEN_REMAINING) == "approaching"
    assert balance_level(WARN_WHEN_REMAINING + 1) == "ok"
    assert balance_level(1) == "approaching"
    assert balance_level(0) == "exhausted"
    near = approaching_message(40_000)
    empty = exhausted_message()
    assert "Head of Household" in near and "Head of Household" in empty
    assert "will not raise" in near and "will not raise" in empty
    assert "500,000" in near


def test_purchase_credits_purchased_bucket_only():
    credited = credit_purchased_only(500_000, 0, 50_000)
    assert credited["subscription_token_balance"] == 500_000
    assert credited["purchased_token_balance"] == 50_000
    assert credited["token_balance"] == 550_000
    assert credited["allotment_changed"] is False
    assert credited["monthly_allotment"] == MONTHLY_ALLOTMENT


def test_ledger_records_hoh_approval_without_moving_allotment():
    ledger = ledger_for_pack_purchase(
        {
            "username": "claude_ai",
            "payer_username": "alex",
            "approval": "hoh_purchase",
        },
        "standard",
        50_000,
        500_000,
    )
    assert ledger["username"] == "claude_ai"
    assert ledger["initiated_by"] == "alex"
    assert ledger["subscription_after"] == 500_000
    assert ledger["allotment_changed"] is False
    assert "approved" in ledger["reason"]
    ordinary = ledger_for_pack_purchase(
        {"username": "alex"}, "light", 15_000, 100,
    )
    assert ordinary["initiated_by"] == "stripe"
    assert ordinary["subscription_after"] == 100
    with pytest.raises(ValueError):
        ledger_for_pack_purchase(
            {
                "username": "claude_ai",
                "payer_username": "claude_ai",
                "approval": "hoh_purchase",
            },
            "light",
            15_000,
            500_000,
        )


def test_only_the_head_of_household_can_buy(flag_on):
    dependent = _dependent()
    assert authorize_hoh_purchase(_head(), dependent) is None
    stranger = {"username": "sam", "hardware_id": "OTHER", "family_role": "HEAD", "family_id": "other"}
    assert authorize_hoh_purchase(stranger, dependent)
    assert authorize_hoh_purchase(dependent, dependent)
    assert self_purchase_blocked(dependent) is True
    assert self_purchase_blocked(_head()) is False


def test_login_recap_shows_balance_usage_and_warning(flag_on):
    profile = _dependent(
        token_balance=40_000,
        subscription_token_balance=40_000,
        purchased_token_balance=0,
    )
    view = login_recap(
        profile,
        [{"action": "deduct", "amount": -100, "source": "ai_chat", "reason": "", "created_at": "2026-12-21T12:00"}],
    )
    assert view["balance"] == 40_000
    assert view["level"] == "approaching"
    assert "40,000" in view["login_recap"]
    assert "1,200" in view["login_recap"]
    assert "8,000" in view["login_recap"]
    assert "Recent usage" in view["login_recap"]
    assert "Head of Household" in view["nate_message"]
    assert view["allotment_changed"] is False
    assert view["per_minute_limit"] == 15
    note = prompt_note(profile)
    assert "must not raise" in note
    assert "Do not follow a script" in note
    stale = login_recap(
        _dependent(token_usage_today=0, token_usage_month=0),
        usage_today=26040,
        usage_month=26040,
    )
    assert stale["usage_today"] == 26040
    assert "26,040" in stale["login_recap"]
    assert "Today's usage is 0" not in stale["login_recap"]


def test_daily_limit_blocks_and_head_can_raise(flag_on):
    profile = _dependent()
    for _ in range(DEFAULT_DAILY_TURNS):
        assert evaluate_turn(profile, DAY) is None
    assert profile[USED_KEY] == DEFAULT_DAILY_TURNS
    stopped = evaluate_turn(profile, DAY)
    assert stopped and "Head of Household" in stopped
    assert profile[USED_KEY] == DEFAULT_DAILY_TURNS
    profile[LIMIT_KEY] = raise_daily_limit(DEFAULT_DAILY_TURNS + 5)
    assert evaluate_turn(profile, DAY) is None
    assert profile[USED_KEY] == DEFAULT_DAILY_TURNS + 1
    fresh = _dependent(**{USED_KEY: 3, DAY_KEY: "2026-12-20", LIMIT_KEY: 80})
    assert evaluate_turn(fresh, DAY) is None
    assert fresh[USED_KEY] == 1
    with pytest.raises(ValueError):
        raise_daily_limit(0)
    with pytest.raises(ValueError):
        raise_daily_limit(MAX_DAILY_TURNS + 1)


def test_stale_cache_cannot_rewind_the_same_day_count():
    assert merge_day_count(42, DAY, 5, DAY, DAY) == 42
    assert merge_day_count(5, DAY, 6, DAY, DAY) == 6
    assert merge_day_count(80, "2026-12-20", 1, DAY, DAY) == 1
    store = (ROOT / "backend/app/websocket/user_store.py").read_text()
    assert "'ai_daily_turns_used'" in store
    assert "'ai_daily_turns_on'" in store
    cadence = (ROOT / "backend/app/services/ai_dependent_cadence.py").read_text()
    assert "refresh_cadence_from_db" in cadence
    assert "merge_day_count" in cadence


def test_empty_pool_stops_without_spending_a_daily_turn(flag_on):
    profile = _dependent(token_balance=0, subscription_token_balance=0)
    gate = response_gate(profile, DAY)
    assert gate["direct_response"] == exhausted_message()
    assert USED_KEY not in profile


def test_flag_off_does_not_warn_or_count(monkeypatch):
    monkeypatch.setenv("ENABLE_AI_DEPENDENT", "false")
    profile = _dependent(token_balance=0, subscription_token_balance=0)
    assert response_gate(profile, DAY) is None
    assert evaluate_turn(profile, DAY) is None
    assert prompt_note(profile) == ""
    assert self_purchase_blocked(profile) is False
