"""Session booking billing — card gate, membership session discounts, cancel refunds.

Policy (client-facing): Pay now on Billing → Invoices as soon as scheduled;
SessionPaymentAgent also charges in the 72h pre-session window. Inner Chamber
$125/session; Sovereign Circle $90/session. Unpaid 24h before start →
auto-cancel (consent by non-payment) and Stripe invoice voided. Client cancel
≥24h → void invoice / refund if paid. Client cancel inside 24h → payment still
due (late_cancel_fee). Coach cancel → refund even inside 24h.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("nate.session_booking_billing")

# Shown in client schedule UI and emails — keep in sync with Flutter copy.
SESSION_PAYMENT_POLICY = (
    "By booking, you agree to pay your session rate with your assigned coach. "
    "Inner Chamber: $125/session. Sovereign Circle: $90/session. "
    "Coach-only: the coach's listed session fee (no membership discount). "
    "Pay now is available on Billing → Invoices as soon as the session is scheduled. "
    "Your default card is also charged automatically in the 72-hour window BEFORE "
    "the session. Payment must be received at least 24 hours before the start. "
    "If you have not paid 24 hours before the session, the session is cancelled "
    "and you consent to that cancellation by non-payment so the slot can be filled. "
    "Cancel 24 hours or more before the start: the invoice is voided and a paid "
    "session is refunded. Cancel inside 24 hours: payment is still due because "
    "that slot cannot be filled. If your coach cancels, a paid session is refunded "
    "even inside 24 hours. A coach-assigned special rate replaces membership "
    "discounts for that client."
)

INVOICE_TAB_NOTE = (
    "Pay now is for sessions that are still on the calendar and for sessions "
    "you already used. Cancelled sessions are removed and their Stripe invoices "
    "are voided. Pay at least 24 hours before the start or the session is "
    "cancelled (non-payment is consent to cancel). Cancel inside 24 hours and "
    "payment is still due. Your card is also charged in the 72 hours before "
    "the appointment. Unpaid invoices are emailed every 7 days until paid. "
    "If your coach used Collect later, the session stays on the calendar and "
    "the invoice is due the same day as the live session. Past-due live "
    "sessions appear here until you update your payment method and pay."
)

# Past scheduled rows: no_show only when there is nothing for SessionPaymentAgent
# to collect. Unpaid priced sessions stay scheduled until the 24h unpaid cancel.
EXPIRE_STALE_NO_SHOW_SQL = """
UPDATE coaching_sessions
   SET status = 'no_show', updated_at = NOW()
 WHERE LOWER(COALESCE(status, '')) = 'scheduled'
   AND scheduled_end < NOW() - INTERVAL '30 minutes'
   AND NOT (
       COALESCE(payment_status, '') = 'pending'
       AND COALESCE(price_cents, 0) > 0
   )
"""

# Membership discounts off the coach's listed rate (cents). CoachN $175 →
# Inner Chamber $125 every session; Sovereign Circle $90 every session.
INNER_CHAMBER_SESSION_DISCOUNT_CENTS = 5000
SOVEREIGN_CIRCLE_SESSION_DISCOUNT_CENTS = 8500

_COUNT_STATUSES_EXCLUDED = (
    "cancelled",
    "canceled",
    "declined",
    "rejected",
    "no_show",
)


def booking_billing_enabled() -> bool:
    return os.getenv("ENABLE_SESSION_BOOKING_BILLING", "true").lower() in (
        "1",
        "true",
        "yes",
    )


def effective_price_cents(price_cents: Any, session_data: Any = None) -> int:
    """Column can be wiped to 0 while session_data still holds the quoted fee."""
    col = 0
    try:
        col = int(price_cents or 0)
    except (TypeError, ValueError):
        col = 0
    data = session_data or {}
    if isinstance(data, str):
        try:
            import json

            data = json.loads(data) if data else {}
        except Exception:
            data = {}
    json_cents = 0
    if isinstance(data, dict):
        raw = data.get("price_cents")
        try:
            json_cents = int(raw or 0)
        except (TypeError, ValueError):
            json_cents = 0
        # Coach-assigned special rate — do not GREATEST back up to a stale quote.
        if data.get("custom_rate") and (json_cents > 0 or col > 0):
            return json_cents if json_cents > 0 else col
    return max(col, json_cents)


# Pending unpaid live sessions follow the client's custom_session_rate_cents.
APPLY_CUSTOM_SESSION_RATE_SQL = """
UPDATE coaching_sessions cs
   SET price_cents = (u.profile_data->>'custom_session_rate_cents')::int,
       session_data = COALESCE(cs.session_data, '{}'::jsonb)
         || jsonb_build_object(
              'price_cents', (u.profile_data->>'custom_session_rate_cents')::int,
              'custom_rate', true,
              'coach_fee', round(
                  (u.profile_data->>'custom_session_rate_cents')::numeric / 100.0, 2)
            ),
       updated_at = NOW()
  FROM users u
 WHERE cs.payment_status = 'pending'
   AND COALESCE(cs.stripe_payment_intent_id, '') = ''
   AND COALESCE(cs.session_data->>'stripe_invoice_id', '') = ''
   AND UPPER(COALESCE(cs.status, '')) IN (
         'SCHEDULED', 'CONFIRMED', 'ACTIVE', 'PENDING_APPROVAL')
   AND (u.hardware_id = cs.client_id::text
        OR u.username = cs.client_id::text
        OR u.id::text = cs.client_id::text)
   AND (u.profile_data->>'custom_session_rate_cents') ~ '^[1-9][0-9]*$'
"""

APPLY_CUSTOM_SESSION_RATE_FOR_CLIENT_SQL = """
UPDATE coaching_sessions cs
   SET price_cents = $2,
       session_data = COALESCE(cs.session_data, '{}'::jsonb)
         || jsonb_build_object(
              'price_cents', $2::int,
              'custom_rate', true,
              'coach_fee', round(($2::numeric) / 100.0, 2)
            ),
       updated_at = NOW()
 WHERE cs.payment_status = 'pending'
   AND COALESCE(cs.stripe_payment_intent_id, '') = ''
   AND COALESCE(cs.session_data->>'stripe_invoice_id', '') = ''
   AND UPPER(COALESCE(cs.status, '')) IN (
         'SCHEDULED', 'CONFIRMED', 'ACTIVE', 'PENDING_APPROVAL')
   AND cs.client_id::text = ANY($1::text[])
"""


def resolve_session_price_cents(
    *,
    custom_cents: Optional[int],
    plan: Optional[str],
    coach_fee_dollars: Any,
    prior_family_sessions: int = 0,
) -> int:
    """Special agreement wins; otherwise membership discount off listed fee."""
    try:
        custom = int(custom_cents) if custom_cents is not None else 0
    except (TypeError, ValueError):
        custom = 0
    if custom > 0:
        return custom
    discount = session_discount_cents(plan, prior_family_sessions)
    return billed_session_cents(coach_fee_dollars, discount)


def fee_cents_from_coach_fee(coach_fee: Any) -> int:
    """Convert coach profile coaching_fee (dollars) to integer cents."""
    try:
        dollars = float(coach_fee or 0)
    except (TypeError, ValueError):
        return 0
    if dollars <= 0:
        return 0
    return int(round(dollars * 100))


def session_discount_cents(plan: str | None, prior_family_sessions_this_month: int = 0) -> int:
    """Membership discount off listed coach rate. Inner Chamber $125; Sovereign Circle $90."""
    from app.constants.tiers import session_plan_bucket

    bucket = session_plan_bucket(plan)
    _ = prior_family_sessions_this_month
    if bucket == "IC":
        return INNER_CHAMBER_SESSION_DISCOUNT_CENTS
    if bucket == "SC":
        return SOVEREIGN_CIRCLE_SESSION_DISCOUNT_CENTS
    return 0


def billed_session_cents(coach_fee_dollars: Any, discount_cents: int) -> int:
    listed = fee_cents_from_coach_fee(coach_fee_dollars)
    if listed <= 0:
        return 0
    return max(0, listed - max(0, int(discount_cents or 0)))


def _month_bounds(dt: datetime) -> Tuple[datetime, datetime]:
    start = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end


def _as_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def _prior_family_sessions_this_month(
    db_pool,
    client_hardware_id: str,
    family_id: str,
    month_start: datetime,
    month_end: datetime,
) -> int:
    if not db_pool:
        return 0
    fid = (family_id or "").strip()
    hid = (client_hardware_id or "").strip()
    if not hid and not fid:
        return 0
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT COUNT(*) AS cnt
                FROM coaching_sessions
                WHERE scheduled_start >= $1 AND scheduled_start < $2
                  AND COALESCE(status, '') <> ALL($3::text[])
                  AND COALESCE(payment_status, '') NOT IN ('refunded', 'waived')
                  AND (
                    ($4 <> '' AND (
                      family_id = $4
                      OR client_id IN (
                        SELECT hardware_id FROM users
                        WHERE deleted_at IS NULL
                          AND (
                            family_id::text = $4
                            OR COALESCE(profile_data->>'family_id', '') = $4
                          )
                      )
                    ))
                    OR client_id = $5
                  )
                """,
                month_start,
                month_end,
                list(_COUNT_STATUSES_EXCLUDED),
                fid,
                hid,
            )
            return int((row["cnt"] if row else 0) or 0)
    except Exception as e:
        logger.warning("prior family session count failed: %s", e)
        return 0


async def quote_session_price_cents(
    db_pool,
    *,
    client_hardware_id: str,
    family_id: str,
    coach_fee_dollars: Any,
    scheduled_start: Any = None,
    client_plan: Optional[str] = None,
) -> int:
    """Client charge in cents: coach-assigned custom rate, else membership discount."""
    plan = client_plan
    custom_cents = None
    if db_pool and client_hardware_id:
        try:
            async with db_pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT COALESCE(profile_data->>'subscription_plan', tier) AS plan,
                           CASE WHEN (profile_data->>'custom_session_rate_cents')
                                     ~ '^[1-9][0-9]*$'
                                THEN (profile_data->>'custom_session_rate_cents')::int
                                ELSE NULL END AS custom_cents
                    FROM users
                    WHERE hardware_id = $1 OR username = $1
                    LIMIT 1
                    """,
                    client_hardware_id,
                )
                if row and row["plan"]:
                    plan = row["plan"]
                if row and row["custom_cents"]:
                    custom_cents = int(row["custom_cents"])
        except Exception as e:
            logger.warning("quote_session_price_cents plan lookup: %s", e)

    if custom_cents and custom_cents > 0:
        return resolve_session_price_cents(
            custom_cents=custom_cents,
            plan=plan,
            coach_fee_dollars=coach_fee_dollars,
            prior_family_sessions=0,
        )

    when = datetime.now(timezone.utc)
    if scheduled_start:
        if isinstance(scheduled_start, datetime):
            when = _as_aware(scheduled_start)
        else:
            try:
                when = _as_aware(
                    datetime.fromisoformat(str(scheduled_start).replace("Z", "+00:00"))
                )
            except Exception:
                pass
    month_start, month_end = _month_bounds(when)
    prior = await _prior_family_sessions_this_month(
        db_pool, client_hardware_id, family_id, month_start, month_end
    )
    return resolve_session_price_cents(
        custom_cents=None,
        plan=plan,
        coach_fee_dollars=coach_fee_dollars,
        prior_family_sessions=prior,
    )


def apply_fee_to_session(session: Dict[str, Any], coach_fee_dollars: float, fee_info: Dict[str, Any]) -> None:
    """Stamp session with billable fields for PG + payment agent."""
    cents = int(session.get("price_cents") or 0) or fee_cents_from_coach_fee(coach_fee_dollars)
    session["coach_fee"] = fee_info.get("coach_fee", coach_fee_dollars)
    session["platform_fee"] = fee_info.get("platform_fee", 0)
    session["coach_payout"] = fee_info.get("coach_payout", 0)
    session["price_cents"] = cents
    if cents > 0 and not session.get("payment_status"):
        session["payment_status"] = "pending"


async def resolve_stripe_customer_id(db_pool, hardware_id: str) -> Optional[str]:
    if not db_pool or not hardware_id:
        return None
    try:
        async with db_pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT stripe_customer_id,
                          profile_data->>'stripe_customer_id' AS pd_cid
                   FROM users
                   WHERE hardware_id = $1 AND deleted_at IS NULL
                   LIMIT 1""",
                hardware_id,
            )
            if not row:
                return None
            return (row["stripe_customer_id"] or row["pd_cid"] or "") or None
    except Exception as e:
        logger.warning("resolve_stripe_customer_id: %s", e)
        return None


async def client_has_card_on_file(db_pool, hardware_id: str) -> bool:
    """True if Stripe customer exists and has at least one card payment method."""
    customer_id = await resolve_stripe_customer_id(db_pool, hardware_id)
    if not customer_id:
        return False
    try:
        import stripe

        stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
        if not stripe.api_key:
            return False
        pms = stripe.PaymentMethod.list(customer=customer_id, type="card", limit=1)
        return bool(pms.data)
    except Exception as e:
        logger.warning("client_has_card_on_file: %s", e)
        return False


def _parse_start(session: Dict[str, Any]) -> Optional[datetime]:
    raw = (session.get("scheduled_start") or session.get("scheduled_at") or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def create_session_refund(stripe, intent_id: str, amount_cents: Optional[int] = None):
    """Refund a session PaymentIntent and reverse the Connect transfer.

    Destination charges leave funds on the connected account unless
    reverse_transfer=True. refund_application_fee returns the platform share
    so the client gets a full refund. Charges without a transfer fall back
    to a plain refund.
    """
    kwargs: Dict[str, Any] = {
        "payment_intent": intent_id,
        "reverse_transfer": True,
        "refund_application_fee": True,
    }
    if amount_cents and int(amount_cents) > 0:
        kwargs["amount"] = int(amount_cents)
    try:
        return stripe.Refund.create(**kwargs)
    except Exception as e:
        logger.info("create_session_refund reverse_transfer fallback: %s", e)
        fallback = {"payment_intent": intent_id}
        if amount_cents and int(amount_cents) > 0:
            fallback["amount"] = int(amount_cents)
        return stripe.Refund.create(**fallback)


async def _issue_session_refund(
    db_pool,
    session: Dict[str, Any],
    *,
    source: str,
) -> Tuple[str, str]:
    """Stripe refund if payment_status is paid. Caller owns the 24h gate."""
    intent_id = (
        session.get("stripe_payment_intent_id")
        or session.get("stripe_payment_intent")
        or ""
    ).strip()
    payment_status = (session.get("payment_status") or "").lower()

    if db_pool and session.get("session_id"):
        try:
            async with db_pool.acquire() as conn:
                row = await conn.fetchrow(
                    """SELECT payment_status, stripe_payment_intent_id, price_cents
                       FROM coaching_sessions WHERE session_id = $1 LIMIT 1""",
                    session["session_id"],
                )
                if row:
                    payment_status = (row["payment_status"] or payment_status or "").lower()
                    intent_id = (row["stripe_payment_intent_id"] or intent_id or "").strip()
        except Exception as e:
            logger.warning("%s PG read: %s", source, e)

    if payment_status != "paid":
        return "not_paid", "no charge to refund"
    if not intent_id:
        return "no_intent", "paid but missing payment intent"

    try:
        import stripe

        stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
        if not stripe.api_key:
            return "error", "STRIPE_SECRET_KEY missing"
        refund = create_session_refund(stripe, intent_id)
        if db_pool:
            async with db_pool.acquire() as conn:
                await conn.execute(
                    """UPDATE coaching_sessions
                       SET payment_status = 'refunded', updated_at = NOW()
                       WHERE session_id = $1""",
                    session.get("session_id"),
                )
                try:
                    import json as _json
                    await conn.execute(
                        """INSERT INTO session_payment_events
                           (session_id, event_type, amount_cents, stripe_payment_intent_id, metadata)
                           VALUES (
                             (SELECT id FROM coaching_sessions WHERE session_id = $1 LIMIT 1),
                             'refund', $2, $3, $4::jsonb
                           )""",
                        session.get("session_id"),
                        int(refund.amount or 0),
                        intent_id,
                        _json.dumps({"source": source, "refund_id": refund.id}),
                    )
                except Exception:
                    pass
                session["payment_status"] = "refunded"
        if db_pool:
            try:
                from app.services.session_zoom_access import revoke_zoom_for_session
                async with db_pool.acquire() as conn:
                    await revoke_zoom_for_session(conn, session, db_pool)
            except Exception as zoom_err:
                logger.warning("%s zoom revoke failed: %s", source, zoom_err)
        return "refunded", refund.id
    except Exception as e:
        logger.warning("%s Stripe: %s", source, e)
        return "error", str(e)


async def refund_on_client_cancel(
    db_pool,
    session: Dict[str, Any],
) -> Tuple[str, str]:
    """Refund if paid and cancel is ≥24h before start.

    Returns (outcome, detail) where outcome is one of:
    refunded | not_paid | too_late | no_intent | error | skipped
    """
    if not booking_billing_enabled():
        return "skipped", "billing disabled"
    start = _parse_start(session)
    if not start:
        return "error", "missing scheduled_start"
    now = datetime.now(timezone.utc)
    if start - now < timedelta(hours=24):
        return "too_late", "inside 24h cancellation window — no refund"
    return await _issue_session_refund(db_pool, session, source="client_cancel")


async def refund_on_coach_cancel(
    db_pool,
    session: Dict[str, Any],
) -> Tuple[str, str]:
    """Coach-initiated: refund if paid, including inside the 24h window."""
    if not booking_billing_enabled():
        return "skipped", "billing disabled"
    return await _issue_session_refund(db_pool, session, source="coach_cancel")
