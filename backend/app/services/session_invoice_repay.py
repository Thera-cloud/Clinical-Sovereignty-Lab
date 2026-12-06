"""Revive stuck session invoices and charge a newly saved payment method.

send_invoice invoices keep the first PaymentIntent. After a decline Stripe
cancels that PI (`previously_declined_do_not_retry`) and the hosted page
tells the client to contact the business — even after they add a new card.
Void + recreate, attach the current default PM, then Invoice.pay.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger("nate.session_invoice_repay")

BLOCKED_OUTCOMES = frozenset({"previously_declined_do_not_retry"})
# requires_payment_method is a normal unpaid send_invoice, not a dead one.
# Treating it as dead voided and recreated the same invoice every 30 minutes.
DEAD_PI = frozenset({"canceled", "cancelled"})
DEAD_INV = frozenset({"void", "voided", "uncollectible"})
REISSUE_CAP = 3
REISSUE_GAP = timedelta(hours=24)
CHARGE_CAP = 3
CHARGE_GAP = timedelta(hours=24)
AUTH_FAILURES = frozenset({"authentication_required", "requires_action"})


def _obj_get(obj: Any, key: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_id(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    return str(getattr(raw, "id", "") or "")


def invoice_customer_id(inv: Any) -> str:
    return _as_id(_obj_get(inv, "customer"))


def invoice_owned_by_customer(inv: Any, customer_id: str) -> bool:
    """True only when the Stripe invoice belongs to this customer id."""
    want = (customer_id or "").strip()
    got = invoice_customer_id(inv)
    return bool(want) and bool(got) and want == got


def pi_status(inv: Any) -> str:
    pi = _obj_get(inv, "payment_intent")
    if not pi:
        return ""
    if isinstance(pi, str):
        return ""
    return str(_obj_get(pi, "status") or "").lower()


def charge_outcome_reason(charge: Any) -> str:
    if not charge or isinstance(charge, str):
        return ""
    outcome = _obj_get(charge, "outcome") or {}
    if not isinstance(outcome, dict):
        outcome = {
            "reason": getattr(outcome, "reason", None),
            "type": getattr(outcome, "type", None),
        }
    return str(outcome.get("reason") or "").lower()


def last_charged_pm_id(inv: Any) -> str:
    charge = _obj_get(inv, "charge")
    if charge and not isinstance(charge, str):
        pm = _obj_get(charge, "payment_method")
        pid = _as_id(pm)
        if pid:
            return pid
    pi = _obj_get(inv, "payment_intent")
    if pi and not isinstance(pi, str):
        return _as_id(_obj_get(pi, "payment_method"))
    return _as_id(_obj_get(inv, "default_payment_method"))


def invoice_needs_revive(inv: Any) -> bool:
    """True when the hosted page / PI can no longer collect payment."""
    status = str(_obj_get(inv, "status") or "").lower()
    if status == "paid":
        return False
    if status in DEAD_INV:
        return True
    if pi_status(inv) in DEAD_PI:
        return True
    charge = _obj_get(inv, "charge")
    if charge and not isinstance(charge, str):
        if str(_obj_get(charge, "status") or "").lower() == "failed":
            if charge_outcome_reason(charge) in BLOCKED_OUTCOMES:
                return True
            if str(_obj_get(charge, "failure_code") or "").lower() == "card_declined":
                return True
    return False


def _parse_iso(value: Any):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def reissue_block_reason(state: Dict[str, Any], now: datetime) -> str:
    """Refuse another void-and-recreate past one per 24 hours or three total."""
    try:
        count = int((state or {}).get("invoice_reissue_count") or 0)
    except (TypeError, ValueError):
        count = 0
    if count >= REISSUE_CAP:
        return "reissue_cap"
    last = _parse_iso((state or {}).get("invoice_reissue_last_at"))
    if count >= 1 and last is not None and (now - last) < REISSUE_GAP:
        return "reissue_24h"
    return ""


def failure_code_of(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    if not code:
        err = getattr(exc, "error", None)
        if isinstance(err, dict):
            code = err.get("code")
        elif err is not None:
            code = getattr(err, "code", None)
    if not code:
        text = str(exc).lower()
        for name in (
            "authentication_required", "requires_action", "expired_card",
            "card_declined", "processing_error",
        ):
            if name in text:
                return name
    return str(code or "unknown").lower()


def charge_attempt_block_reason(state: Dict[str, Any], pm: str, now: datetime) -> str:
    """Hold automatic retries: same card once per 24h, three total.

    A decline or an authentication failure is not retried on that card.
    A different card starts the count over.
    """
    card = (pm or "").strip()
    if not card or str((state or {}).get("auto_charge_pm") or "") != card:
        return ""
    failure = str((state or {}).get("auto_charge_last_failure") or "").lower()
    if failure in AUTH_FAILURES:
        return "authentication_required"
    if failure == "card_declined":
        return "card_declined"
    try:
        count = int((state or {}).get("auto_charge_fail_count") or 0)
    except (TypeError, ValueError):
        count = 0
    if count >= CHARGE_CAP:
        return "charge_cap"
    last = _parse_iso((state or {}).get("auto_charge_last_at"))
    if count >= 1 and last is not None and (now - last) < CHARGE_GAP:
        return "charge_24h"
    return ""


def next_charge_failure_state(state: Dict[str, Any], pm: str, failure: str, now: datetime) -> Dict[str, Any]:
    card = (pm or "").strip()
    prev = str((state or {}).get("auto_charge_pm") or "")
    if prev == card:
        try:
            count = int((state or {}).get("auto_charge_fail_count") or 0) + 1
        except (TypeError, ValueError):
            count = 1
    else:
        count = 1
    code = (failure or "unknown").lower()[:80]
    patch = {
        "auto_charge_pm": card,
        "auto_charge_fail_count": count,
        "auto_charge_last_at": now.isoformat(),
        "auto_charge_last_failure": code,
    }
    if code == "card_declined":
        patch["charge_blocked_pm"] = card
    return patch


def next_reissue_state(state: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    try:
        count = int((state or {}).get("invoice_reissue_count") or 0) + 1
    except (TypeError, ValueError):
        count = 1
    return {
        "invoice_reissue_count": count,
        "invoice_reissue_last_at": now.isoformat(),
    }


def should_skip_auto_pay(inv: Any, current_pm: str) -> bool:
    """Do not Invoice.pay the same declined PM. A new PM must be charged."""
    pm = (current_pm or "").strip()
    if not pm:
        return True
    last = last_charged_pm_id(inv)
    if last and last == pm and invoice_needs_revive(inv):
        return True
    return False


def _ensure_stripe():
    import stripe

    if not getattr(stripe, "api_key", None):
        stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
    return stripe


def retrieve_invoice(invoice_id: str):
    stripe = _ensure_stripe()
    return stripe.Invoice.retrieve(
        invoice_id,
        expand=["payment_intent", "charge", "charge.outcome"],
    )


def customer_default_pm(customer_id: str) -> str:
    if not customer_id:
        return ""
    stripe = _ensure_stripe()
    cu = stripe.Customer.retrieve(customer_id)
    inv = _obj_get(cu, "invoice_settings")
    raw = None
    if isinstance(inv, dict):
        raw = inv.get("default_payment_method")
    elif inv is not None:
        raw = getattr(inv, "default_payment_method", None)
    pid = _as_id(raw)
    if pid:
        return pid
    cards = stripe.PaymentMethod.list(customer=customer_id, type="card", limit=1)
    data = getattr(cards, "data", None) or []
    return _as_id(data[0]) if data else ""


async def _persist_invoice(db, invoice, extra: Optional[Dict[str, Any]] = None) -> None:
    if not db:
        return
    meta = _obj_get(invoice, "metadata") or {}
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    sid = str((meta or {}).get("session_id") or "")
    from app.services.session_invoice_ledger import persist_session_invoice

    async def _run(conn):
        row = None
        if sid:
            row = await conn.fetchrow(
                "SELECT id FROM coaching_sessions WHERE session_id = $1", sid,
            )
        if not row:
            inv_id = _as_id(invoice)
            row = await conn.fetchrow(
                """SELECT id FROM coaching_sessions
                    WHERE session_data->>'stripe_invoice_id' = $1 LIMIT 1""",
                inv_id,
            )
        if row:
            await persist_session_invoice(conn, row["id"], invoice, extra=extra)

    if hasattr(db, "acquire"):
        async with db.acquire() as conn:
            await _run(conn)
    else:
        await _run(db)


async def _session_already_collected(db, invoice) -> Optional[str]:
    """Reason string when the invoice's session is already paid via another
    PaymentIntent, else None. DB unavailable → None (invoice path keeps its
    own Stripe-side 'paid' idempotency)."""
    if not db:
        return None
    meta = _obj_get(invoice, "metadata") or {}
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    sid = str((meta or {}).get("session_id") or "")
    if not sid:
        return None
    this_pi = _as_id(_obj_get(invoice, "payment_intent"))
    from app.services.session_charge_guard import session_collected_elsewhere

    async def _run(conn):
        return await session_collected_elsewhere(conn, sid, this_pi)

    try:
        if hasattr(db, "acquire"):
            async with db.acquire() as conn:
                return await _run(conn)
        return await _run(db)
    except Exception as e:
        logger.warning("_session_already_collected %s: %s", sid, e)
        return None


async def _mark_paid(db, invoice) -> None:
    if not db:
        return
    from app.services.session_invoice_ledger import mark_session_paid_from_invoice

    payload = invoice.to_dict() if hasattr(invoice, "to_dict") else {
        "id": _as_id(invoice),
        "amount_paid": _obj_get(invoice, "amount_paid") or 0,
        "hosted_invoice_url": _obj_get(invoice, "hosted_invoice_url"),
        "metadata": dict(_obj_get(invoice, "metadata") or {}),
        "status": _obj_get(invoice, "status"),
    }

    async def _run(conn):
        await mark_session_paid_from_invoice(conn, payload)
        try:
            from app.services.session_collect_later import on_session_invoice_paid
            await on_session_invoice_paid(conn, payload)
        except Exception as e:
            logger.warning("on_session_invoice_paid: %s", e)

    if hasattr(db, "acquire"):
        async with db.acquire() as conn:
            await _run(conn)
    else:
        await _run(db)


class RecreateResult:
    def __init__(self, invoice: Any, voided: bool, old_id: str):
        self.invoice = invoice
        self.voided = voided
        self.old_id = old_id


def _session_data_of(row) -> Dict[str, Any]:
    if not row:
        return {}
    try:
        raw = row["session_data"]
    except (KeyError, TypeError, IndexError):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def _row_id(row):
    if not row:
        return None
    try:
        return row["id"]
    except (KeyError, TypeError, IndexError):
        return None


async def _with_conn(db, fn):
    if db is None:
        return None
    if getattr(db, "acquire", None) is not None:
        async with db.acquire() as conn:
            return await fn(conn)
    return await fn(db)


async def _load_billing_row(db, inv):
    meta = _obj_get(inv, "metadata") or {}
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    sid = str((meta or {}).get("session_id") or "")
    inv_id = _as_id(inv)

    async def _run(conn):
        if sid:
            row = await conn.fetchrow(
                """SELECT id, session_data, price_cents, status, payment_status
                     FROM coaching_sessions WHERE session_id = $1 LIMIT 1""",
                sid,
            )
            if row:
                return row
        if inv_id:
            return await conn.fetchrow(
                """SELECT id, session_data, price_cents, status, payment_status
                     FROM coaching_sessions
                    WHERE session_data->>'stripe_invoice_id' = $1 LIMIT 1""",
                inv_id,
            )
        return None

    try:
        return await _with_conn(db, _run)
    except Exception as e:
        logger.warning("billing state load failed: %s", e)
        return None


async def _save_billing_patch(db, session_uuid, patch: Dict[str, Any]) -> None:
    if not session_uuid or not patch:
        return

    async def _run(conn):
        await conn.execute(
            """UPDATE coaching_sessions
                  SET session_data = COALESCE(session_data, '{}'::jsonb) || $2::jsonb,
                      updated_at = NOW()
                WHERE id = $1""",
            session_uuid,
            json.dumps(patch),
        )

    try:
        await _with_conn(db, _run)
    except Exception as e:
        logger.warning("billing state save failed: %s", e)


async def _record_event(db, session_uuid, event_type: str, amount_cents: int, note: str = "") -> None:
    if not session_uuid:
        return
    from app.services.session_payment_agent import insert_payment_event

    async def _run(conn):
        await insert_payment_event(
            conn, session_uuid, event_type, amount_cents, note=note,
        )

    try:
        await _with_conn(db, _run)
    except Exception as e:
        logger.warning("payment event %s failed: %s", event_type, e)


async def _send_auth_link_once(db, stripe, inv, state, session_uuid, now) -> None:
    """Email the hosted pay link once when the card must be authenticated."""
    if (state or {}).get("auth_link_sent_at"):
        return
    try:
        stripe.Invoice.send_invoice(_as_id(inv))
    except Exception as e:
        logger.warning("pay link send failed: %s", e)
        return
    stamp = {"auth_link_sent_at": now.isoformat()}
    await _save_billing_patch(db, session_uuid, stamp)
    if isinstance(state, dict):
        state.update(stamp)
    logger.warning("pay link sent once")


def _recreate_invoice(old, declined_pm: str = "") -> RecreateResult:
    stripe = _ensure_stripe()
    customer = _as_id(_obj_get(old, "customer"))
    amount = int(_obj_get(old, "amount_due") or _obj_get(old, "total") or 0)
    meta = _obj_get(old, "metadata") or {}
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    meta = dict(meta or {})
    sid = str(meta.get("session_id") or "")
    desc = str(_obj_get(old, "description") or f"Session {sid}")[:200]
    status = str(_obj_get(old, "status") or "").lower()
    old_id = _as_id(old)
    voided = False
    if old_id and status in ("open", "draft"):
        try:
            stripe.Invoice.void_invoice(old_id)
            voided = True
        except Exception as e:
            logger.info("void before recreate %s: %s", old_id, e)
    from app.services.session_invoice_ledger import create_open_session_invoice
    from app.services.session_collect_later import invoice_due_unix

    extra = {k: v for k, v in meta.items() if k != "type"}
    extra["revived_from"] = old_id
    if declined_pm:
        extra["declined_pm"] = str(declined_pm)[:80]
    created = create_open_session_invoice(
        customer_id=customer,
        amount_cents=amount,
        session_id_str=sid or old_id,
        description=desc,
        due_date=invoice_due_unix(datetime.now(timezone.utc)),
        extra_metadata=extra,
    )
    if not created:
        raise RuntimeError("create_open_session_invoice returned none")
    return RecreateResult(created, voided, old_id)


def session_charge_block(row, invoice_id: str) -> str:
    """Refuse a charge that is not tied to one billable session.

    No row means the invoice names a session that is not in the system.
    A closed session is not billable. A second open invoice for a session
    that already has one is not a second fee.
    """
    if row is None:
        return "no session on file"
    status = None
    try:
        status = row["status"]
    except (KeyError, TypeError, IndexError):
        status = None
    if status:
        from app.services.session_invoice_ledger import session_invoice_visible
        try:
            visible_row = dict(row)
        except Exception:
            visible_row = {}
        if not session_invoice_visible(visible_row):
            return "session is not billable"
    canonical = str(_session_data_of(row).get("stripe_invoice_id") or "")
    if canonical and invoice_id and canonical != invoice_id:
        return "session already has an invoice"
    return ""


def declined_card_held(state: Dict[str, Any], pm: str) -> bool:
    """True when this card already failed and must not be charged again."""
    card = (pm or "").strip()
    blocked = str((state or {}).get("charge_blocked_pm") or "")
    return bool(card) and blocked == card


def payment_retry_status(result: Dict[str, Any]) -> str:
    """Admin retry says revived only when a new invoice was actually issued."""
    if result.get("paid"):
        return "retried"
    if result.get("revived"):
        return "revived"
    return "unchanged"


async def pay_or_revive_open_invoice(
    db,
    *,
    invoice_id: str,
    payment_method_id: Optional[str] = None,
    charge: bool = True,
    manual: bool = False,
) -> Dict[str, Any]:
    """Attach current PM, recreate if the PI is dead, optionally off-session pay.

    manual=True is the pay-link and admin retry path. It may re-issue one dead
    invoice without charging. Automatic callers leave a declined card alone.
    """
    out: Dict[str, Any] = {
        "invoice_id": invoice_id,
        "paid": False,
        "revived": False,
        "hosted_url": None,
        "error": None,
        "skipped_same_declined_pm": False,
    }
    if not invoice_id or not str(invoice_id).startswith("in_"):
        out["error"] = "invoice_id required"
        return out
    stripe = _ensure_stripe()
    if not stripe.api_key:
        out["error"] = "stripe unavailable"
        return out
    try:
        inv = retrieve_invoice(invoice_id)
    except Exception as e:
        out["error"] = str(e)[:180]
        return out

    status = str(_obj_get(inv, "status") or "").lower()
    out["hosted_url"] = _obj_get(inv, "hosted_invoice_url")
    if status == "paid":
        out["paid"] = True
        await _mark_paid(db, inv)
        return out

    pm = (payment_method_id or "").strip()
    if not pm:
        pm = customer_default_pm(_as_id(_obj_get(inv, "customer")))

    now = datetime.now(timezone.utc)
    row = await _load_billing_row(db, inv)
    linked = session_charge_block(row, _as_id(inv))
    if linked:
        out["error"] = linked
        logger.warning("auto charge held: %s", linked)
        return out
    state = _session_data_of(row)
    session_uuid = _row_id(row)
    amount_cents = int(_obj_get(inv, "amount_due") or _obj_get(inv, "total") or 0)

    permanent = bool(charge) and (
        should_skip_auto_pay(inv, pm) or declined_card_held(state, pm)
    )
    attempt_block = charge_attempt_block_reason(state, pm, now) if charge and pm else ""
    # A person asking for a pay link may get one new invoice. Do not charge it.
    manual_reissue = bool(manual) and invoice_needs_revive(inv)
    if permanent and not manual_reissue:
        out["skipped_same_declined_pm"] = True
        out["error"] = out["error"] or "no card or same declined card"
        return out

    if attempt_block and not manual_reissue:
        out["skipped_same_declined_pm"] = True
        out["error"] = attempt_block
        logger.warning("auto charge held: %s", attempt_block)
        if attempt_block == "authentication_required":
            await _send_auth_link_once(db, stripe, inv, state, session_uuid, now)
        return out

    if invoice_needs_revive(inv):
        reason = reissue_block_reason(state, now)
        if reason:
            out["error"] = reason
            logger.warning("invoice reissue refused %s: %s", invoice_id, reason)
            return out
        try:
            declined = str(state.get("charge_blocked_pm") or "") or last_charged_pm_id(inv)
            recreated = _recreate_invoice(inv, declined_pm=declined)
            inv = recreated.invoice
            out["revived"] = True
            out["invoice_id"] = _as_id(inv)
            await _persist_invoice(db, inv, extra={"invoice_revived": True})
            patch = next_reissue_state(state, now)
            await _save_billing_patch(db, session_uuid, patch)
            if recreated.voided:
                await _record_event(
                    db, session_uuid, "invoice_voided", amount_cents, note=recreated.old_id,
                )
            await _record_event(
                db, session_uuid, "invoice_reissued", amount_cents, note=_as_id(inv),
            )
            logger.warning("invoice reissued count=%s", patch["invoice_reissue_count"])
            state.update(patch)
            if permanent or attempt_block:
                charge = False
        except Exception as e:
            out["error"] = f"revive failed: {e}"[:180]
            logger.warning("pay_or_revive recreate %s: %s", invoice_id, e)
            return out

    if pm and charge:
        try:
            stripe.Invoice.modify(_as_id(inv), default_payment_method=pm)
        except Exception as e:
            logger.info("Invoice.modify default PM %s: %s", _as_id(inv), e)

    # Double-collection guard: if the linked session was already paid by a
    # different PaymentIntent (card charge), never auto-pay this invoice too.
    if charge and pm:
        blocked = await _session_already_collected(db, inv)
        if blocked:
            out["error"] = f"double collection blocked: {blocked}"[:180]
            out["double_collection_blocked"] = True
            logger.error("pay_or_revive %s: %s — NOT charging", _as_id(inv), blocked)
            charge = False

    if charge and pm:
        try:
            try:
                inv = stripe.Invoice.pay(
                    _as_id(inv), payment_method=pm, off_session=True,
                )
            except TypeError:
                inv = stripe.Invoice.pay(_as_id(inv), payment_method=pm)
        except Exception as e:
            code = failure_code_of(e)
            out["error"] = str(e)[:180]
            patch = next_charge_failure_state(state, pm, code, now)
            await _save_billing_patch(db, session_uuid, patch)
            state.update(patch)
            await _record_event(db, session_uuid, "charge_failed", amount_cents, note=code)
            logger.warning("Invoice.pay failed code=%s", code)
            if code in AUTH_FAILURES:
                await _send_auth_link_once(db, stripe, inv, state, session_uuid, now)
            try:
                inv = retrieve_invoice(_as_id(inv))
            except Exception:
                pass

    status = str(_obj_get(inv, "status") or "").lower()
    out["hosted_url"] = _obj_get(inv, "hosted_invoice_url")
    out["paid"] = status == "paid"
    if out["paid"]:
        await _mark_paid(db, inv)
        out["error"] = None
    elif out["revived"] and out["hosted_url"]:
        try:
            stripe.Invoice.send_invoice(_as_id(inv))
        except Exception as e:
            logger.info("send_invoice %s: %s", _as_id(inv), e)
    return out


def is_session_invoice(inv) -> bool:
    """True for coaching-session invoices — never membership/subscription invoices."""
    meta = _obj_get(inv, "metadata") or {}
    if hasattr(meta, "to_dict"):
        meta = meta.to_dict()
    meta = dict(meta or {})
    if str(meta.get("type") or "") == "session_fee":
        return True
    if str(meta.get("collect_later") or "").lower() in ("true", "1", "yes"):
        return True
    return str(meta.get("session_id") or "").startswith("SES_")


async def heal_open_session_invoices(db) -> int:
    """Charge open session invoices when the client has a default card.

    No card: skip the invoice retrieve and the charge. A card: try the
    invoice even when it is still payable. pay_or_revive holds repeat tries.
    """
    if not db:
        return 0
    stripe = _ensure_stripe()
    if not stripe.api_key:
        return 0
    paid = 0
    try:
        for inv in stripe.Invoice.list(status="open", limit=40).auto_paging_iter():
            if not is_session_invoice(inv):
                continue
            if not customer_default_pm(_as_id(_obj_get(inv, "customer"))):
                continue
            result = await pay_or_revive_open_invoice(db, invoice_id=inv.id, charge=True)
            if result.get("paid"):
                paid += 1
    except Exception as e:
        logger.warning("heal_open_session_invoices: %s", e)
    return paid


async def try_charge_overdue_for_user(db, user_id: str) -> int:
    """After a card is saved/starred: revive stuck invoices and charge the new PM."""
    if not db or not user_id:
        return 0
    paid = 0
    try:
        stripe = _ensure_stripe()
        if not stripe.api_key:
            return 0
        async with db.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT hardware_id, username,
                          COALESCE(NULLIF(stripe_customer_id, ''),
                                   profile_data->>'stripe_customer_id') AS cid
                     FROM users
                    WHERE hardware_id = $1 OR username = $1 OR id::text = $1
                    LIMIT 1""",
                user_id,
            )
        if not row or not row["cid"]:
            return 0
        pm = customer_default_pm(row["cid"])
        if not pm:
            return 0
        invoices = stripe.Invoice.list(customer=row["cid"], status="open", limit=20)
        for inv in invoices.data:
            result = await pay_or_revive_open_invoice(
                db, invoice_id=inv.id, payment_method_id=pm, charge=True,
            )
            if result.get("paid"):
                paid += 1
    except Exception as e:
        logger.warning("try_charge_overdue_for_user: %s", e)
    return paid
