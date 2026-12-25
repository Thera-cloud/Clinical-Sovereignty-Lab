"""Portal routes for an AI dependent's own token pool.

Mounted under /api/billing by the billing router, so the existing auth
dependency applies. Checkout credits the dependent only after Stripe pays.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services.ai_dependent_cadence import (
    raise_daily_limit,
)
from app.services.ai_dependent_tokens import (
    HOH_PURCHASE_APPROVAL,
    as_profile,
    authorize_hoh_purchase,
    enabled,
    is_ai_dependent_profile,
    is_head_of_household,
    login_recap,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai-dependent", tags=["ai-dependent"])

_USER_SQL = """
    SELECT username, role, hardware_id, id::text AS uid, profile_data,
           COALESCE(token_balance, 0) AS token_balance,
           COALESCE(subscription_token_balance, 0) AS subscription_token_balance,
           COALESCE(purchased_token_balance, 0) AS purchased_token_balance
    FROM users
    WHERE deleted_at IS NULL
      AND (username = $1 OR hardware_id = $1 OR id::text = $1)
    LIMIT 1
"""


class DependentPackPurchase(BaseModel):
    pack_id: str
    dependent_username: str
    success_url: Optional[str] = "https://app.sovereignsanctuary.net/payment-complete"
    cancel_url: Optional[str] = "https://app.sovereignsanctuary.net/payment-cancelled"


class DailyLimitUpdate(BaseModel):
    dependent_username: str
    daily_turn_limit: int = Field(..., ge=1, le=2000)


def _pool(request: Request):
    pool = getattr(request.app.state, "db_pool", None)
    if pool is None:
        raise HTTPException(503, "Database unavailable")
    return pool


def _caller_id(request: Request) -> str:
    ident = str(getattr(request.state, "user_id", "") or "")
    if not ident:
        raise HTTPException(401, "Sign in required")
    return ident


def _merged_row(row: Any) -> dict:
    profile = as_profile(row["profile_data"] if row else {})
    if row:
        profile["username"] = row["username"]
        profile["hardware_id"] = row["hardware_id"]
        profile["role"] = row["role"]
        profile["token_balance"] = row["token_balance"]
        profile["subscription_token_balance"] = row["subscription_token_balance"]
        profile["purchased_token_balance"] = row["purchased_token_balance"]
    return profile


async def _load_user(conn, ident: str):
    if not ident:
        return None
    return await conn.fetchrow(_USER_SQL, ident)


async def _recent_usage(conn, username: str) -> list:
    rows = await conn.fetch(
        """
        SELECT action, amount, COALESCE(source, '') AS source,
               COALESCE(reason, '') AS reason, created_at
        FROM token_transactions
        WHERE username = $1
          AND action IN ('deduct', 'usage', 'purchase')
        ORDER BY created_at DESC
        LIMIT 8
        """,
        username,
    )
    return [
        {
            "action": r["action"],
            "amount": r["amount"],
            "source": r["source"],
            "reason": r["reason"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else "",
        }
        for r in rows
    ]


async def _usage_totals(conn, username: str) -> tuple[int, int]:
    """Today and this month from the token ledger. Profile counters can stay at 0."""
    row = await conn.fetchrow(
        """
        SELECT
          COALESCE(SUM(ABS(amount)) FILTER (
            WHERE created_at >= date_trunc('day', NOW())
          ), 0) AS today,
          COALESCE(SUM(ABS(amount)) FILTER (
            WHERE created_at >= date_trunc('month', NOW())
          ), 0) AS month
        FROM token_transactions
        WHERE username = $1
          AND action IN ('deduct', 'usage')
        """,
        username,
    )
    if not row:
        return 0, 0
    return int(row["today"] or 0), int(row["month"] or 0)


async def _dependents_for(conn, head: dict) -> list:
    hardware = str(head.get("hardware_id") or "")
    username = str(head.get("username") or "")
    family = str(head.get("family_id") or "")
    keys = [k for k in (hardware, username) if k]
    rows = await conn.fetch(
        """
        SELECT username, role, hardware_id, id::text AS uid, profile_data,
               COALESCE(token_balance, 0) AS token_balance,
               COALESCE(subscription_token_balance, 0) AS subscription_token_balance,
               COALESCE(purchased_token_balance, 0) AS purchased_token_balance
        FROM users
        WHERE deleted_at IS NULL
          AND (
                profile_data->>'guardian_id' = ANY($1::text[])
             OR profile_data->>'head_of_household_id' = ANY($1::text[])
             OR ($2 <> '' AND profile_data->>'family_id' = $2)
          )
        """,
        keys or [""],
        family,
    )
    found = []
    for row in rows:
        profile = _merged_row(row)
        if authorize_hoh_purchase(head, profile) is None:
            found.append(profile)
    return found


async def _publish_reload(username: str) -> None:
    try:
        from app.services.api_server import _get_auth_redis

        redis = await _get_auth_redis()
        if redis:
            import json
            await redis.publish("nate:user_reload", json.dumps({"username": username}))
    except Exception as exc:
        logger.warning("ai dependent reload publish failed: %s", exc)


@router.get("/login-snapshot")
async def login_snapshot(request: Request):
    """Balance and recent usage at login. Empty when the feature is off."""
    if not enabled():
        return {"applies": False, "enabled": False}
    pool = _pool(request)
    async with pool.acquire() as conn:
        row = await _load_user(conn, _caller_id(request))
        if not row:
            return {"applies": False, "enabled": True}
        profile = _merged_row(row)
        if is_ai_dependent_profile(profile):
            recent = await _recent_usage(conn, row["username"])
            today_used, month_used = await _usage_totals(conn, row["username"])
            view = login_recap(
                profile, recent, row, usage_today=today_used, usage_month=month_used
            )
            view["enabled"] = True
            return view
        if is_head_of_household(profile):
            dependents = []
            for dep in await _dependents_for(conn, profile):
                recent = await _recent_usage(conn, dep.get("username") or "")
                today_used, month_used = await _usage_totals(conn, dep.get("username") or "")
                item = login_recap(
                    dep, recent, None, usage_today=today_used, usage_month=month_used
                )
                item["role"] = "ai_dependent"
                dependents.append(item)
            if not dependents:
                return {"applies": False, "enabled": True, "role": "head_of_household"}
            return {
                "applies": True,
                "enabled": True,
                "role": "head_of_household",
                "per_minute_limit": 15,
                "dependents": dependents,
            }
    return {"applies": False, "enabled": True}


@router.post("/token-packs/purchase")
async def purchase_for_dependent(body: DependentPackPurchase, request: Request):
    """Head of Household checkout. Tokens land in the dependent's purchased bucket."""
    if not enabled():
        raise HTTPException(404, "AI dependent token purchases are off")
    from app.services.stripe_integration import TOKEN_PACKS, StripeService

    if body.pack_id not in TOKEN_PACKS:
        raise HTTPException(400, f"Invalid pack: {body.pack_id}")
    pool = _pool(request)
    async with pool.acquire() as conn:
        caller_row = await _load_user(conn, _caller_id(request))
        dep_row = await _load_user(conn, body.dependent_username.strip())
    if not caller_row or not dep_row:
        raise HTTPException(404, "Account not found")
    caller = _merged_row(caller_row)
    dependent = _merged_row(dep_row)
    reason = authorize_hoh_purchase(caller, dependent)
    if reason:
        raise HTTPException(403, reason)
    email = str(caller.get("email") or "")
    name = str(caller.get("name") or caller.get("username") or "")
    svc = StripeService(pool)
    result = await svc.purchase_token_pack(
        user_id=str(caller_row["uid"]),
        username=str(dep_row["username"]),
        email=email,
        name=name,
        pack_id=body.pack_id,
        success_url=body.success_url or "",
        cancel_url=body.cancel_url or "",
        payer_username=str(caller_row["username"]),
        approval=HOH_PURCHASE_APPROVAL,
    )
    return {
        "checkout_url": result.checkout_url,
        "session_id": result.session_id,
        "credits": "purchased_token_balance",
        "beneficiary_username": dep_row["username"],
        "allotment_changed": False,
        "monthly_allotment": 500_000,
    }


@router.post("/daily-limit")
async def update_daily_limit(body: DailyLimitUpdate, request: Request):
    """Head of Household sets the daily turn cap. The cap cannot be removed."""
    if not enabled():
        raise HTTPException(404, "AI dependent daily limit is off")
    try:
        limit = raise_daily_limit(body.daily_turn_limit)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    pool = _pool(request)
    async with pool.acquire() as conn:
        caller_row = await _load_user(conn, _caller_id(request))
        dep_row = await _load_user(conn, body.dependent_username.strip())
        if not caller_row or not dep_row:
            raise HTTPException(404, "Account not found")
        caller = _merged_row(caller_row)
        dependent = _merged_row(dep_row)
        reason = authorize_hoh_purchase(caller, dependent)
        if reason:
            raise HTTPException(403, reason)
        await conn.execute(
            """
            UPDATE users SET profile_data = jsonb_set(
                COALESCE(profile_data, '{}'::jsonb),
                '{ai_daily_turn_limit}',
                to_jsonb($1::int),
                true
            )
            WHERE username = $2
            """,
            limit,
            dep_row["username"],
        )
    await _publish_reload(str(dep_row["username"]))
    return {
        "dependent_username": dep_row["username"],
        "daily_turn_limit": limit,
        "per_minute_limit": 15,
        "allotment_changed": False,
    }
