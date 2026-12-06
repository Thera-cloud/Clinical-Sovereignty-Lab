"""Revive stuck session invoices when the saved card changes."""

import json
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.session_invoice_repay import (
    invoice_needs_revive,
    invoice_owned_by_customer,
    is_session_invoice,
    last_charged_pm_id,
    should_skip_auto_pay,
)
from app.services.session_payment_agent import SessionPaymentAgent


def _stuck_invoice(pm="pm_old"):
    return SimpleNamespace(
        status="open",
        payment_intent=SimpleNamespace(status="canceled", payment_method=pm),
        charge=SimpleNamespace(
            status="failed",
            payment_method=pm,
            failure_code="card_declined",
            outcome={"reason": "previously_declined_do_not_retry", "type": "blocked"},
        ),
        default_payment_method=None,
        hosted_invoice_url="https://invoice.stripe.com/i/old",
    )


def test_needs_revive_canceled_pi():
    inv = _stuck_invoice()
    assert invoice_needs_revive(inv) is True
    assert last_charged_pm_id(inv) == "pm_old"


def test_skip_same_declined_pm_not_new_card():
    inv = _stuck_invoice("pm_8921")
    assert should_skip_auto_pay(inv, "pm_8921") is True
    assert should_skip_auto_pay(inv, "pm_6398") is False
    assert should_skip_auto_pay(inv, "") is True


def test_waiting_send_invoice_is_not_revived():
    inv = SimpleNamespace(
        status="open",
        payment_intent=SimpleNamespace(status="requires_payment_method", payment_method=None),
        charge=None,
        default_payment_method=None,
    )
    assert invoice_needs_revive(inv) is False


def test_paid_invoice_does_not_revive():
    inv = SimpleNamespace(
        status="paid",
        payment_intent=SimpleNamespace(status="succeeded"),
        charge=None,
        default_payment_method="pm_ok",
    )
    assert invoice_needs_revive(inv) is False
    assert should_skip_auto_pay(inv, "pm_ok") is False


def test_72h_charge_query_skips_collect_later():
    src = open(SessionPaymentAgent._run_one_cycle.__code__.co_filename, encoding="utf-8").read()
    assert "session_data->>'collect_later'" in src
    assert "charge_blocked_pm" in src
    assert "heal_open_session_invoices" in src
    assert "issue_confirm_token" in src
    assert "confirm_request_48h" in src
    assert "sync_default_pm_from_stripe" in src


def test_invoice_owned_by_customer_gate():
    inv = SimpleNamespace(customer="cus_bill")
    assert invoice_owned_by_customer(inv, "cus_bill") is True
    assert invoice_owned_by_customer(inv, "cus_other") is False


def test_is_session_invoice_not_subscription():
    assert is_session_invoice(SimpleNamespace(metadata={"type": "session_fee"})) is True
    assert is_session_invoice(SimpleNamespace(metadata={"session_id": "SES_1"})) is True
    assert is_session_invoice(SimpleNamespace(metadata={"collect_later": "true"})) is True
    assert is_session_invoice(SimpleNamespace(metadata={"type": "subscription"})) is False


def test_reissue_block_reason_one_per_day_and_three_total():
    from app.services.session_invoice_repay import reissue_block_reason

    now = datetime(2026, 12, 6, 17, 0, tzinfo=timezone.utc)
    assert reissue_block_reason({}, now) == ""
    recent = {"invoice_reissue_count": 1, "invoice_reissue_last_at": (now - timedelta(hours=1)).isoformat()}
    assert reissue_block_reason(recent, now) == "reissue_24h"
    aged = {"invoice_reissue_count": 1, "invoice_reissue_last_at": (now - timedelta(hours=25)).isoformat()}
    assert reissue_block_reason(aged, now) == ""
    assert reissue_block_reason({"invoice_reissue_count": 3}, now) == "reissue_cap"


@pytest.mark.asyncio
async def test_reissue_is_recorded_then_refused_within_24h(monkeypatch, caplog):
    from app.services import session_invoice_repay as repay

    holder = {
        "id": "11111111-1111-1111-1111-111111111111",
        "session_data": {},
        "price_cents": 9000,
        "payment_status": "pending",
        "stripe_payment_intent_id": "",
        "billing_obligation": None,
    }
    events = []
    voids = []

    async def fetchrow(sql, *args):
        return holder

    async def execute(sql, *args):
        if "session_data" in str(sql):
            holder["session_data"] = {**holder["session_data"], **json.loads(args[1])}
        events.append(args[1] if "session_payment_events" in str(sql) else None)
        return "UPDATE 1"

    old = SimpleNamespace(
        id="in_old", status="open", customer="cus_1", amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.com/i/old",
        metadata={"session_id": "SES_1", "type": "session_fee"},
        payment_intent=SimpleNamespace(status="canceled", payment_method="pm_old"),
        charge=None, description="Session",
    )
    new = SimpleNamespace(
        id="in_new", status="open", customer="cus_1", amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.com/i/new",
        metadata={"session_id": "SES_1", "type": "session_fee"},
        payment_intent=None, charge=None,
    )
    stripe_mod = SimpleNamespace(
        api_key="sk_test",
        Invoice=SimpleNamespace(
            void_invoice=lambda iid: voids.append(iid),
            modify=lambda *a, **k: None,
            pay=lambda *a, **k: new,
            send_invoice=lambda *a, **k: None,
        ),
    )
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "retrieve_invoice", lambda _id: old)
    monkeypatch.setattr(repay, "invoice_needs_revive", lambda _inv: True)
    monkeypatch.setattr(repay, "should_skip_auto_pay", lambda _inv, _pm: False)

    async def _no_persist(*a, **k):
        return None

    monkeypatch.setattr(repay, "_persist_invoice", _no_persist)
    monkeypatch.setattr(
        "app.services.session_invoice_ledger.create_open_session_invoice",
        lambda **k: new,
    )
    conn = SimpleNamespace(fetchrow=fetchrow, execute=execute)
    with caplog.at_level(logging.WARNING, logger="nate.session_invoice_repay"):
        first = await repay.pay_or_revive_open_invoice(
            conn, invoice_id="in_old", payment_method_id="pm_new", charge=True,
        )
        second = await repay.pay_or_revive_open_invoice(
            conn, invoice_id="in_old", payment_method_id="pm_new", charge=True,
        )
    assert first["revived"] is True
    assert voids == ["in_old"]
    assert "invoice_reissued" in events
    assert "invoice_voided" in events
    assert "invoice reissued count=1" in caplog.text
    assert second["revived"] is False
    assert second["error"] == "reissue_24h"
    assert voids == ["in_old"]
    assert "invoice reissue refused" in caplog.text


def test_charge_attempt_holds_same_card_and_resets_on_a_new_one():
    from app.services.session_invoice_repay import charge_attempt_block_reason

    now = datetime(2026, 12, 6, 17, 0, tzinfo=timezone.utc)
    assert charge_attempt_block_reason({}, "pm_1", now) == ""
    recent = {
        "auto_charge_pm": "pm_1",
        "auto_charge_fail_count": 1,
        "auto_charge_last_at": (now - timedelta(hours=1)).isoformat(),
        "auto_charge_last_failure": "expired_card",
    }
    assert charge_attempt_block_reason(recent, "pm_1", now) == "charge_24h"
    assert charge_attempt_block_reason(recent, "pm_2", now) == ""
    aged = dict(recent, auto_charge_last_at=(now - timedelta(hours=25)).isoformat())
    assert charge_attempt_block_reason(aged, "pm_1", now) == ""
    capped = dict(recent, auto_charge_fail_count=3, auto_charge_last_at=(now - timedelta(days=3)).isoformat())
    assert charge_attempt_block_reason(capped, "pm_1", now) == "charge_cap"
    auth = dict(recent, auto_charge_last_failure="authentication_required")
    assert charge_attempt_block_reason(auth, "pm_1", now) == "authentication_required"
    declined = dict(recent, auto_charge_last_failure="card_declined", auto_charge_last_at=(now - timedelta(days=3)).isoformat())
    assert charge_attempt_block_reason(declined, "pm_1", now) == "card_declined"


@pytest.mark.asyncio
async def test_failed_charge_is_not_retried_for_24h(monkeypatch, caplog):
    from app.services import session_invoice_repay as repay

    holder = {
        "id": "11111111-1111-1111-1111-111111111111",
        "session_data": {},
        "price_cents": 9000,
        "payment_status": "pending",
        "stripe_payment_intent_id": "",
        "billing_obligation": None,
    }
    events = []
    pays = []
    sent = []

    async def fetchrow(sql, *args):
        return holder

    async def execute(sql, *args):
        if "session_data" in str(sql):
            holder["session_data"] = {**holder["session_data"], **json.loads(args[1])}
        if "session_payment_events" in str(sql):
            events.append(args[1])
        return "UPDATE 1"

    inv = SimpleNamespace(
        id="in_open", status="open", customer="cus_1", amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.com/i/open",
        metadata={"session_id": "SES_1", "type": "session_fee"},
        payment_intent=SimpleNamespace(status="requires_payment_method", payment_method=None),
        charge=None,
    )

    class Expired(Exception):
        code = "expired_card"

    stripe_mod = SimpleNamespace(
        api_key="sk_test",
        Invoice=SimpleNamespace(
            modify=lambda *a, **k: None,
            pay=lambda *a, **k: pays.append(a[0]) or (_ for _ in ()).throw(Expired("expired_card")),
            send_invoice=lambda iid: sent.append(iid),
        ),
    )
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "retrieve_invoice", lambda _id: inv)
    conn = SimpleNamespace(fetchrow=fetchrow, execute=execute)
    with caplog.at_level(logging.WARNING, logger="nate.session_invoice_repay"):
        first = await repay.pay_or_revive_open_invoice(
            conn, invoice_id="in_open", payment_method_id="pm_1", charge=True,
        )
        second = await repay.pay_or_revive_open_invoice(
            conn, invoice_id="in_open", payment_method_id="pm_1", charge=True,
        )
    assert first["paid"] is False
    assert pays == ["in_open"]
    assert "charge_failed" in events
    assert holder["session_data"]["auto_charge_fail_count"] == 1
    assert "Invoice.pay failed code=expired_card" in caplog.text
    assert second["error"] == "charge_24h"
    assert pays == ["in_open"]
    assert sent == []


@pytest.mark.asyncio
async def test_authentication_failure_sends_the_pay_link_once(monkeypatch):
    from app.services import session_invoice_repay as repay

    holder = {
        "id": "11111111-1111-1111-1111-111111111111",
        "session_data": {},
        "price_cents": 9000,
        "payment_status": "pending",
        "stripe_payment_intent_id": "",
        "billing_obligation": None,
    }
    pays = []
    sent = []

    async def fetchrow(sql, *args):
        return holder

    async def execute(sql, *args):
        if "session_data" in str(sql):
            holder["session_data"] = {**holder["session_data"], **json.loads(args[1])}
        return "UPDATE 1"

    inv = SimpleNamespace(
        id="in_auth", status="open", customer="cus_1", amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.com/i/auth",
        metadata={"session_id": "SES_1", "type": "session_fee"},
        payment_intent=SimpleNamespace(status="requires_action"),
        charge=None,
    )

    class NeedsAuth(Exception):
        code = "authentication_required"

    stripe_mod = SimpleNamespace(
        api_key="sk_test",
        Invoice=SimpleNamespace(
            modify=lambda *a, **k: None,
            pay=lambda *a, **k: pays.append(1) or (_ for _ in ()).throw(NeedsAuth("authentication_required")),
            send_invoice=lambda iid: sent.append(iid),
        ),
    )
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "retrieve_invoice", lambda _id: inv)
    conn = SimpleNamespace(fetchrow=fetchrow, execute=execute)
    await repay.pay_or_revive_open_invoice(
        conn, invoice_id="in_auth", payment_method_id="pm_1", charge=True,
    )
    await repay.pay_or_revive_open_invoice(
        conn, invoice_id="in_auth", payment_method_id="pm_1", charge=True,
    )
    assert pays == [1]
    assert sent == ["in_auth"]


def test_retry_status_says_revived_only_after_a_new_invoice():
    from app.services.session_invoice_repay import declined_card_held, payment_retry_status

    assert payment_retry_status({"paid": True}) == "retried"
    assert payment_retry_status({"revived": True, "hosted_url": "https://invoice.stripe.com/i/x"}) == "revived"
    assert payment_retry_status({"hosted_url": "https://invoice.stripe.com/i/x", "revived": False}) == "unchanged"
    assert declined_card_held({"charge_blocked_pm": "pm_old"}, "pm_old") is True
    assert declined_card_held({"charge_blocked_pm": "pm_old"}, "pm_new") is False


@pytest.mark.asyncio
async def test_manual_reissue_does_not_charge_the_declined_card(monkeypatch):
    from app.services import session_invoice_repay as repay
    from app.services.session_invoice_repay import payment_retry_status

    holder = {
        "id": "11111111-1111-1111-1111-111111111111",
        "session_data": {"charge_blocked_pm": "pm_old"},
        "price_cents": 9000,
        "payment_status": "pending",
        "stripe_payment_intent_id": "",
        "billing_obligation": None,
    }
    pays = []
    voids = []
    metas = []

    async def fetchrow(sql, *args):
        return holder

    async def execute(sql, *args):
        if "session_data" in str(sql):
            holder["session_data"] = {**holder["session_data"], **json.loads(args[1])}
        return "UPDATE 1"

    old = _stuck_invoice("pm_old")
    old.id = "in_dead"
    old.customer = "cus_1"
    old.amount_due = 9000
    old.metadata = {"session_id": "SES_1", "type": "session_fee"}
    old.description = "Session"
    new = SimpleNamespace(
        id="in_live", status="open", customer="cus_1", amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.com/i/live",
        metadata={"session_id": "SES_1"}, payment_intent=None, charge=None,
    )
    stripe_mod = SimpleNamespace(
        api_key="sk_test",
        Invoice=SimpleNamespace(
            void_invoice=lambda iid: voids.append(iid),
            modify=lambda *a, **k: None,
            pay=lambda *a, **k: pays.append(a[0]),
            send_invoice=lambda *a, **k: None,
        ),
    )
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "retrieve_invoice", lambda _id: old)

    async def _no_persist(*a, **k):
        return None

    monkeypatch.setattr(repay, "_persist_invoice", _no_persist)
    monkeypatch.setattr(
        "app.services.session_invoice_ledger.create_open_session_invoice",
        lambda **k: metas.append(k.get("extra_metadata") or {}) or new,
    )
    conn = SimpleNamespace(fetchrow=fetchrow, execute=execute)
    automatic = await repay.pay_or_revive_open_invoice(
        conn, invoice_id="in_dead", payment_method_id="pm_old", charge=True,
    )
    assert automatic["revived"] is False
    assert automatic["error"] == "no card or same declined card"
    assert voids == []
    manual = await repay.pay_or_revive_open_invoice(
        conn, invoice_id="in_dead", payment_method_id="pm_old", charge=True, manual=True,
    )
    assert manual["revived"] is True
    assert pays == []
    assert voids == ["in_dead"]
    assert metas[0].get("declined_pm") == "pm_old"
    assert payment_retry_status(automatic) == "unchanged"
    assert payment_retry_status(manual) == "revived"


@pytest.mark.asyncio
async def test_heal_charges_a_card_on_file_and_skips_a_client_with_none(monkeypatch):
    from app.services import session_invoice_repay as repay

    calls = []
    invoices = [
        SimpleNamespace(id="in_none", customer="cus_none", metadata={"type": "session_fee"}),
        SimpleNamespace(id="in_card", customer="cus_card", metadata={"type": "session_fee"}),
        SimpleNamespace(id="in_sub", customer="cus_card", metadata={"type": "subscription"}),
    ]
    stripe_mod = SimpleNamespace(
        api_key="sk_test",
        Invoice=SimpleNamespace(
            list=lambda **k: SimpleNamespace(auto_paging_iter=lambda: iter(invoices)),
        ),
    )
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "customer_default_pm", lambda cid: "pm_1" if cid == "cus_card" else "")

    def _no_retrieve(_id):
        raise AssertionError("retrieve without a card")

    monkeypatch.setattr(repay, "retrieve_invoice", _no_retrieve)

    async def fake_pay(db, **kwargs):
        calls.append(kwargs["invoice_id"])
        return {"paid": kwargs["invoice_id"] == "in_card"}

    monkeypatch.setattr(repay, "pay_or_revive_open_invoice", fake_pay)
    paid = await repay.heal_open_session_invoices(object())
    assert calls == ["in_card"]
    assert paid == 1


def test_admin_retry_and_portal_webhook_use_revive():
    from pathlib import Path
    root = Path(SessionPaymentAgent._run_one_cycle.__code__.co_filename).parents[1]
    admin = (root / "routers" / "admin.py").read_text(encoding="utf-8")
    stripe_src = (root / "services" / "stripe_integration.py").read_text(encoding="utf-8")
    assert "pay_or_revive_open_invoice" in admin
    assert "_stripe.Invoice.pay(invoice.id)" not in admin
    assert "setup_intent.succeeded" in stripe_src
    assert "mirror_default_payment_method" in stripe_src
    billing = (root / "routers" / "billing.py").read_text(encoding="utf-8")
    assert "/session-confirm" in billing
    assert "_assert_invoice_owner" in billing
    booking = (root / "services" / "session_booking_billing.py").read_text(encoding="utf-8")
    assert "reverse_transfer" in booking
