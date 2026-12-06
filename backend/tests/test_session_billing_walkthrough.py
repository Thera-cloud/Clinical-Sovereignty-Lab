"""One fake client, one real session, walked from the 72-hour notice to the
24-hour cancel. The healer runs every 30 minutes. A missing session and a
second invoice for the same session must not be charged."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services.session_invoice_ledger import session_invoice_visible
from app.services.session_payment_agent import (
    ATTEMPT_GRACE,
    SessionPaymentAgent,
    card_attempt_is_fresh,
)


SESSION_UUID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
APPOINTMENT = datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc)


class Declined(Exception):
    code = "card_declined"


class World:
    """In-memory client. Exactly one coaching session exists."""

    def __init__(self):
        self.session = {
            "id": SESSION_UUID,
            "session_id": "SES_REAL",
            "status": "SCHEDULED",
            "payment_status": "pending",
            "price_cents": 9000,
            "stripe_payment_intent_id": "",
            "billing_obligation": "",
            "client_id": "CLIENT_FAKE_BILLING",
            "client_email": "fake-billing-walk@example.invalid",
            "client_name": "Fake Client",
            "client_timezone": "America/New_York",
            "coach_name": "Coach Test",
            "scheduled_at": APPOINTMENT,
            "scheduled_end": APPOINTMENT + timedelta(hours=1),
            "zoom_link": "",
            "zoom_host_url": "",
            "session_data": {"stripe_invoice_id": "in_real"},
        }
        self.notes = set()
        self.dunning = 0

    def acquire(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def _is_real(self, key) -> bool:
        return key in (SESSION_UUID, "SES_REAL", "in_real")

    async def fetchrow(self, sql, *args):
        text = str(sql)
        key = args[0] if args else None
        if "FROM users" in text:
            return {
                "username": "fake_billing_walk",
                "hardware_id": "CLIENT_FAKE_BILLING",
                "email": "fake-billing-walk@example.invalid",
                "name": "Fake Client",
            }
        if "coaching_sessions" in text or "session_id = $1" in text:
            if self._is_real(key):
                return self.session
            return None
        return None

    async def fetchval(self, sql, *args):
        text = str(sql)
        if "payment_due_72h" in text:
            return (args[0], "payment_due_72h") in self.notes
        if "notification_type = $2" in text:
            return (args[0], args[1]) in self.notes
        return None

    async def execute(self, sql, *args):
        text = " ".join(str(sql).split())
        if "session_notifications" in text and "INSERT" in text:
            if "payment_due_72h" in text:
                self.notes.add((args[0], "payment_due_72h"))
            elif len(args) >= 2:
                self.notes.add((args[0], args[1]))
            return "INSERT 1"
        if "stripe_invoice_dunning" in text:
            self.dunning += 1
            return "INSERT 1"
        if "session_data" in text:
            for arg in args:
                if isinstance(arg, str) and arg.startswith("{"):
                    self.session["session_data"].update(json.loads(arg))
            return "UPDATE 1"
        return "OK"


def _invoice(iid, session_id):
    return SimpleNamespace(
        id=iid,
        status="open",
        customer="cus_fake",
        amount_due=9000,
        hosted_invoice_url="https://invoice.stripe.test/i/" + iid,
        metadata={"type": "session_fee", "session_id": session_id},
        payment_intent=SimpleNamespace(status="requires_payment_method", payment_method=None),
        charge=None,
        default_payment_method=None,
        description="Coaching session",
    )


@pytest.mark.asyncio
async def test_fake_client_timeline_does_not_loop_or_overcharge(monkeypatch):
    from app.services import session_invoice_repay as repay

    world = World()
    emails = []

    class Notify:
        async def _send_email(self, email, subject, body):
            emails.append(subject)

    agent = SessionPaymentAgent(db_pool=world, app_state=SimpleNamespace(notification_system=Notify()))
    notice = {
        "id": SESSION_UUID,
        "client_id": "CLIENT_FAKE_BILLING",
        "client_email": "fake-billing-walk@example.invalid",
        "client_phone": "",
        "client_name": "Fake Client",
        "client_timezone": "America/New_York",
        "coach_name": "Coach Test",
        "payment_status": "pending",
        "scheduled_at": APPOINTMENT,
        "scheduled_end": APPOINTMENT + timedelta(hours=1),
        "zoom_link": "",
        "zoom_host_url": "",
    }

    # 72 hours out: one payment notice. A second pass the same day does not send again.
    await agent._send_payment_reminder(world, notice, 9000)
    await agent._send_payment_reminder(world, notice, 9000)
    # 48 hours out: one reminder. A second pass does not send again.
    await agent._send_48h_reminder(world, notice)
    await agent._send_48h_reminder(world, notice)
    assert emails == [
        "Payment Due — Upcoming Session",
        "Session Reminder — 48 Hours",
    ]
    assert ("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "payment_due_72h") in world.notes
    assert ("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "reminder_48h") in world.notes

    real = _invoice("in_real", "SES_REAL")
    orphan = _invoice("in_orphan", "SES_GHOST")
    extra = _invoice("in_extra", "SES_REAL")
    by_id = {inv.id: inv for inv in (real, orphan, extra)}
    pays = []
    voids = []

    class Card:
        @staticmethod
        def pay(iid, **kwargs):
            pays.append(iid)
            raise Declined("card was declined")

        @staticmethod
        def modify(*args, **kwargs):
            return None

        @staticmethod
        def send_invoice(iid):
            emails.append("invoice-sent:" + iid)

        @staticmethod
        def void_invoice(iid):
            voids.append(iid)

        @staticmethod
        def list(**kwargs):
            return SimpleNamespace(auto_paging_iter=lambda: iter(by_id.values()), data=list(by_id.values()))

    stripe_mod = SimpleNamespace(api_key="sk_test", Invoice=Card, Customer=SimpleNamespace(retrieve=lambda cid: None))
    monkeypatch.setattr(repay, "_ensure_stripe", lambda: stripe_mod)
    monkeypatch.setattr(repay, "retrieve_invoice", lambda iid: by_id[iid])
    monkeypatch.setattr(repay, "customer_default_pm", lambda cid: "pm_fake" if cid == "cus_fake" else "")

    # One real session. Healer every 30 minutes for 24 hours (48 cycles).
    for _ in range(48):
        await repay.heal_open_session_invoices(world)

    assert world.session["session_id"] == "SES_REAL"
    assert pays == ["in_real"]
    assert voids == []
    assert "in_orphan" not in pays
    assert "in_extra" not in pays
    assert world.session["session_data"].get("charge_blocked_pm") == "pm_fake"
    assert int(world.session["session_data"].get("auto_charge_fail_count") or 0) == 1

    # The declined card is not fresh an hour later, so the 24-hour cancel may proceed.
    attempted = datetime.now(timezone.utc) - ATTEMPT_GRACE - timedelta(minutes=5)
    world.session["session_data"]["last_card_attempt_at"] = attempted.isoformat()
    assert card_attempt_is_fresh(world.session["session_data"]) is False

    # Cancel removes the session from the billable set. Clearing the decline
    # memory proves the stop is the missing billable session, not the card cap.
    world.session["status"] = "cancelled"
    world.session["payment_status"] = "cancelled"
    world.session["session_data"].pop("charge_blocked_pm", None)
    world.session["session_data"].pop("auto_charge_fail_count", None)
    world.session["session_data"].pop("auto_charge_last_failure", None)
    assert session_invoice_visible(world.session) is False
    await repay.heal_open_session_invoices(world)
    assert pays == ["in_real"]

    held = await repay.pay_or_revive_open_invoice(world, invoice_id="in_orphan", charge=True)
    assert held["error"] == "no session on file"
    assert pays == ["in_real"]

    # Dunning emails the one open invoice that belongs to the real session,
    # and stays silent for the invoice whose session does not exist.
    import stripe as stripe_pkg

    monkeypatch.setattr(stripe_pkg, "api_key", "sk_test", raising=False)
    monkeypatch.setattr(stripe_pkg.Invoice, "list", lambda **k: Card.list(), raising=False)
    before = len(emails)
    world.session["status"] = "SCHEDULED"
    world.session["payment_status"] = "pending"
    from app.services.session_invoice_ledger import remind_open_stripe_invoices

    sent = await remind_open_stripe_invoices(world, Notify())
    assert sent == 1
    assert len(emails) == before + 1
    assert world.dunning == 1
