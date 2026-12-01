"""Regression tests: coach-scheduled sessions must not auto-cancel on creation time."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import pg_data_helpers
from app.services.session_payment_agent import (
    SessionPaymentAgent,
    _APPT_TIME,
    _APPT_TIME_BARE,
    _NOT_CANCELLED,
    _NOT_CANCELLED_BARE,
)


class _AsyncCtx:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *args):
        return False


class _MockPool:
    def __init__(self, conn):
        self._conn = conn

    def acquire(self):
        return _AsyncCtx(self._conn)


@pytest.mark.asyncio
async def test_upsert_session_pg_syncs_scheduled_at_and_payment_windows():
    conn = AsyncMock()
    pool = _MockPool(conn)
    start = datetime(2026, 5, 22, 17, 0, tzinfo=timezone.utc)

    ok = await pg_data_helpers.upsert_session_pg(
        pool,
        {
            "session_id": "SES_TEST_SCHED_SYNC",
            "client_id": "CLIENT_ZACKS99_ID",
            "coach_id": "COACH_COACHN_ID",
            "scheduled_start": start.isoformat(),
            "scheduled_end": (start + timedelta(minutes=50)).isoformat(),
            "status": "scheduled",
            "payment_status": "pending",
            "price_cents": 0,
        },
    )

    assert ok is True
    conn.execute.assert_awaited_once()
    sql = conn.execute.await_args.args[0]
    assert "scheduled_at" in sql
    assert "payment_due_at" in sql
    assert "cancellation_deadline" in sql
    assert "COALESCE(EXCLUDED.scheduled_start, EXCLUDED.scheduled_at)" in sql

    params = conn.execute.await_args.args[1:]
    assert params[7] == start  # scheduled_start
    assert params[9] == start  # scheduled_at mirrors start
    assert params[10] == start - timedelta(hours=72)
    assert params[11] == start - timedelta(hours=24)


@pytest.mark.asyncio
async def test_payment_agent_overdue_query_uses_appointment_time_and_price_guard():
    conn = AsyncMock()
    conn.fetch = AsyncMock(return_value=[])
    conn.execute = AsyncMock()

    pool = _MockPool(conn)
    agent = SessionPaymentAgent(db_pool=pool, app_state=None)
    await agent._run_one_cycle()

    overdue_fetch = next(
        (call for call in conn.fetch.await_args_list
         if "COALESCE(scheduled_start, scheduled_at) <=" in call.args[0]),
        None,
    )
    assert overdue_fetch is not None
    sql = overdue_fetch.args[0]
    assert _APPT_TIME_BARE in sql
    assert "COALESCE(price_cents, 0) > 0" in sql
    assert "collect_later" in sql
    assert _NOT_CANCELLED_BARE in sql
    assert "stripe_invoice_id" not in sql or "late_cancel_fee" in sql
    assert "scheduled_at <" not in sql.replace(_APPT_TIME_BARE, "")


def test_payment_agent_sql_constants_use_coalesce():
    assert "scheduled_start" in _APPT_TIME
    assert "scheduled_at" in _APPT_TIME
    assert "NOT IN" in _NOT_CANCELLED
    assert "CANCELLED" in _NOT_CANCELLED
    assert "RESCHEDULED" in _NOT_CANCELLED
    assert "CANCELED" in _NOT_CANCELLED


@pytest.mark.asyncio
async def test_payment_agent_does_not_cancel_free_coach_booking():
    """Future appt + pending + price_cents=0: overdue SELECT must return no rows."""
    conn = AsyncMock()
    captured = []

    async def _fetch(sql, *args):
        captured.append(sql)
        if "payment_status = 'pending'" in sql and "COALESCE(price_cents, 0) > 0" in sql:
            return []
        return []

    conn.fetch = _fetch
    conn.execute = AsyncMock()

    agent = SessionPaymentAgent(db_pool=_MockPool(conn), app_state=None)
    await agent._run_one_cycle()

    cancel_sql = [
        c.args[0]
        for c in conn.execute.await_args_list
        if c.args and "payment_status = 'cancelled'" in str(c.args[0])
    ]
    assert cancel_sql == []
    assert any("COALESCE(price_cents, 0) > 0" in q for q in captured)


@pytest.mark.asyncio
async def test_payment_agent_clone_skip_does_not_start_or_cycle(monkeypatch):
    monkeypatch.setenv("IS_CLONE", "true")
    conn = AsyncMock()
    conn.fetch = AsyncMock()
    agent = SessionPaymentAgent(db_pool=_MockPool(conn), app_state=None)
    await agent.start()
    assert agent._running is False
    assert agent._task is None
    await agent._run_one_cycle()
    conn.fetch.assert_not_awaited()


def test_calendar_pg_status_filter_is_case_insensitive():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "websocket" / "bridge_handlers_v2.py"
    text = src.read_text(encoding="utf-8")
    assert "LOWER(status) IN ('scheduled', 'active', 'pending_approval')" in text
    assert "scheduled_start < NOW()" in text
    assert "cancelled_by_google" in text
    assert '_st_raw not in ("scheduled", "active", "pending_approval")' in text
    assert '"cancelled", "canceled", "rescheduled"' in text


@pytest.mark.asyncio
async def test_refund_on_client_cancel_too_late_inside_24h(monkeypatch):
    from app.services.session_booking_billing import refund_on_client_cancel

    monkeypatch.setenv("ENABLE_SESSION_BOOKING_BILLING", "true")
    start = datetime.now(timezone.utc) + timedelta(hours=12)
    outcome, detail = await refund_on_client_cancel(
        None,
        {
            "scheduled_start": start.isoformat(),
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_x",
        },
    )
    assert outcome == "too_late"
    assert "24h" in detail


@pytest.mark.asyncio
async def test_refund_on_client_cancel_ge_24h_paid(monkeypatch):
    import sys
    import types
    from app.services.session_booking_billing import refund_on_client_cancel

    monkeypatch.setenv("ENABLE_SESSION_BOOKING_BILLING", "true")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_s3")
    stripe_mod = types.ModuleType("stripe")

    captured = {}

    class _Refund:
        @staticmethod
        def create(**kw):
            captured.update(kw)
            return types.SimpleNamespace(amount=5000, id="re_s3")

    stripe_mod.Refund = _Refund
    monkeypatch.setitem(sys.modules, "stripe", stripe_mod)
    start = datetime.now(timezone.utc) + timedelta(hours=48)
    outcome, detail = await refund_on_client_cancel(
        None,
        {
            "session_id": "SES_PAID",
            "scheduled_start": start.isoformat(),
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_paid",
        },
    )
    assert outcome == "refunded"
    assert detail == "re_s3"
    assert captured.get("reverse_transfer") is True
    assert captured.get("refund_application_fee") is True


@pytest.mark.asyncio
async def test_refund_on_coach_cancel_inside_24h_still_refunds_if_paid(monkeypatch):
    import sys
    import types
    from app.services.session_booking_billing import refund_on_coach_cancel

    monkeypatch.setenv("ENABLE_SESSION_BOOKING_BILLING", "true")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_s4")
    stripe_mod = types.ModuleType("stripe")

    class _Refund:
        @staticmethod
        def create(**_kw):
            return types.SimpleNamespace(amount=5000, id="re_s4")

    stripe_mod.Refund = _Refund
    monkeypatch.setitem(sys.modules, "stripe", stripe_mod)
    start = datetime.now(timezone.utc) + timedelta(hours=12)
    outcome, detail = await refund_on_coach_cancel(
        None,
        {
            "session_id": "SES_COACH_PAID",
            "scheduled_start": start.isoformat(),
            "payment_status": "paid",
            "stripe_payment_intent_id": "pi_paid",
        },
    )
    assert outcome == "refunded"
    assert detail == "re_s4"


def test_hide_schedule_link_future_cancels_past_stays_reference():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py"
    text = src.read_text(encoding="utf-8")
    start = text.index("async def hide_schedule_link(")
    end = text.index("async def cancel_session(")
    chunk = text[start:end]
    assert "apply_coach_session_cancel" in chunk
    assert "future_remove" in chunk
    assert "hide_session_schedule_link" in chunk
    assert "calendar reference kept" in chunk


def test_send_session_link_notifies_without_zoom():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py"
    text = src.read_text(encoding="utf-8")
    start = text.index("async def _send_session_link(")
    end = text.index("# Zoom meeting map")
    chunk = text[start:end]
    assert 'result["error"] = "no_zoom_link"' not in chunk
    assert "if join_url:" in chunk
    assert "Join Zoom:" in chunk


def test_schedule_session_quotes_price_and_always_notifies():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py"
    text = src.read_text(encoding="utf-8")
    start = text.index("async def schedule_session(")
    end = text.index("async def resend_session_link(")
    chunk = text[start:end]
    assert "quote_session_price_cents" in chunk
    assert '0 if _is_consultation else None' not in chunk
    assert 'if (session.get("zoom_link") or "").strip():' not in chunk
    assert "await _send_session_link(request, session)" in chunk
    assert "you can only schedule your own sessions" in chunk
    assert '"payment_status": "waived" if _is_consultation else "pending"' in chunk


def test_client_session_list_hides_other_coaches_and_host_link():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py"
    text = src.read_text(encoding="utf-8")
    start = text.index("async def get_client_sessions(")
    end = text.index("async def get_coach_sessions(")
    chunk = text[start:end]
    assert "if user_role != \"ADMIN\" and current_user != client_id and not is_host:" in chunk
    assert 'item["zoom_host_url"] = ""' in chunk


def test_resend_session_link_allows_empty_zoom():
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py"
    text = src.read_text(encoding="utf-8")
    start = text.index("async def resend_session_link(")
    end = text.index("@router.get(\"/upcoming/{user_id}\")")
    chunk = text[start:end]
    assert "has no Zoom link to resend" not in chunk


def test_expire_stale_skips_unpaid_priced_sessions():
    from app.services.session_booking_billing import EXPIRE_STALE_NO_SHOW_SQL

    sql = " ".join(EXPIRE_STALE_NO_SHOW_SQL.split())
    assert "no_show" in sql
    assert "payment_status" in sql
    assert "price_cents" in sql
    assert "pending" in sql
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "app" / "routers" / "sessions.py").read_text()
    start = text.index("async def expire_stale_sessions(")
    end = text.index("async def get_session(")
    assert "EXPIRE_STALE_NO_SHOW_SQL" in text[start:end]
    assert "status = 'no_show'" not in text[start:end].replace("EXPIRE_STALE_NO_SHOW_SQL", "")


@pytest.mark.asyncio
async def test_payment_agent_overdue_notifies_unpaid_client(monkeypatch):
    called = {}

    async def fake_notify(_pool, session, **kw):
        called["session"] = session
        called["kw"] = kw
        return {"email": False, "sms": False}

    monkeypatch.setattr(
        "app.services.session_approval.notify_client_of_coach_cancel",
        fake_notify,
    )
    coach_called = {}

    async def fake_coach(_pool, session, **kw):
        coach_called["session"] = session
        return {"email": True, "sms": False}

    monkeypatch.setattr(
        "app.services.session_approval.notify_coach_of_client_cancel",
        fake_coach,
    )
    conn = AsyncMock()

    async def _fetch(sql, *args):
        if "COALESCE(scheduled_start, scheduled_at) <=" in sql and "price_cents" in sql:
            return [{
                "id": "11111111-1111-1111-1111-111111111111",
                "session_id": "SES_S6_UNPAID",
                "coach_id": "audit_coach_hw",
                "client_id": "audit_client_hw",
                "scheduled_at": datetime.now(timezone.utc),
                "session_data": {
                    "last_card_attempt_at": (
                        datetime.now(timezone.utc) - timedelta(hours=2)
                    ).isoformat(),
                },
            }]
        return []

    conn.fetch = _fetch
    conn.fetchrow = AsyncMock(return_value=None)
    conn.execute = AsyncMock()
    agent = SessionPaymentAgent(db_pool=_MockPool(conn), app_state=None)
    await agent._run_one_cycle()
    assert called["session"]["session_id"] == "SES_S6_UNPAID"
    assert called["kw"]["template"] == "session_cancelled_unpaid"
    assert "24-hour" in called["kw"]["sms_body"]
    assert coach_called["session"]["session_id"] == "SES_S6_UNPAID"


def test_card_attempt_grace_is_one_hour():
    from app.services.session_payment_agent import card_attempt_is_fresh

    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    fresh = {"last_card_attempt_at": datetime(2026, 12, 1, 11, 10, tzinfo=timezone.utc).isoformat()}
    stale = {"last_card_attempt_at": datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc).isoformat()}
    assert card_attempt_is_fresh(fresh, now) is True
    assert card_attempt_is_fresh(stale, now) is False
    assert card_attempt_is_fresh({}, now) is False


@pytest.mark.asyncio
async def test_final_attempt_includes_pending_and_skips_same_pass_cancel():
    conn = AsyncMock()
    captured = []

    async def _fetch(sql, *args):
        captured.append(sql)
        if "final-card-attempt" in sql:
            return [{
                "id": "22222222-2222-2222-2222-222222222222",
                "session_id_str": "SES_HELD",
                "price_cents": 10000,
                "stripe_customer_id": "",
                "session_data": {},
            }]
        return []

    conn.fetch = _fetch
    conn.execute = AsyncMock()
    agent = SessionPaymentAgent(db_pool=_MockPool(conn), app_state=None)
    await agent._run_one_cycle()

    final_sql = [q for q in captured if "final-card-attempt" in q]
    assert len(final_sql) == 1
    assert "PENDING_APPROVAL" in final_sql[0]
    assert "stripe_invoice_id" not in final_sql[0]
    executed = " ".join(str(c.args[0]) for c in conn.execute.await_args_list if c.args)
    assert "payment_status = 'cancelled'" not in executed
    assert "last_card_attempt_at" in executed


def test_cancel_sql_excludes_declined():
    assert "DECLINED" in _NOT_CANCELLED_BARE
    assert "DECLINED" in _NOT_CANCELLED
