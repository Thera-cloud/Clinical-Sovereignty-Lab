"""Zoom stays closed until a priced session is paid. No live Zoom or Stripe."""

import pytest

from app.services.session_zoom_access import defer_zoom_until_paid
from app.services.session_zoom_repair import mint_session_zoom


def test_priced_pending_waits():
    assert defer_zoom_until_paid({"payment_status": "pending", "price_cents": 10000}) is True


def test_paid_waived_free_and_hold_do_not_wait():
    assert defer_zoom_until_paid({"payment_status": "paid", "price_cents": 10000}) is False
    assert defer_zoom_until_paid({"payment_status": "waived", "price_cents": 10000}) is False
    assert defer_zoom_until_paid({"payment_status": "pending", "price_cents": 0}) is False
    assert defer_zoom_until_paid({
        "payment_status": "pending",
        "price_cents": 10000,
        "collect_later": True,
    }) is False
    assert defer_zoom_until_paid({
        "payment_status": "pending",
        "price_cents": 10000,
        "session_type": "consultation",
    }) is False
    assert defer_zoom_until_paid({
        "payment_status": "pending",
        "price_cents": 10000,
        "session_data": {"collect_later": "true"},
    }) is False


class _MustNotCall:
    async def ensure_scheduled_meeting(self, **_kwargs):
        raise AssertionError("Zoom was created before payment")


@pytest.mark.asyncio
async def test_mint_does_not_create_before_payment():
    session = {"payment_status": "pending", "price_cents": 10000, "session_id": "SES_TEST"}
    out, created = await mint_session_zoom(session, _MustNotCall())
    assert created is False
    assert out["session_id"] == "SES_TEST"


def test_payment_cycle_wires_revoke_and_create():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app/services/session_payment_agent.py").read_text()
    assert "revoke_zoom_until_paid" in src
    assert "ensure_zoom_for_paid" in src
    assert "Join Zoom:" in src
