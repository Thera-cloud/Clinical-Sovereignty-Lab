"""AI dependent token pool: warnings, login recap, and Head of Household purchases.

The monthly allotment stays 500,000. A completed token-pack purchase by the
Head of Household adds tokens to the dependent's purchased bucket only.
That purchase is the approval to add tokens. Nothing else raises the allotment.

Chat still hits the existing bridge hard stop when the balance cannot cover a
turn. This module supplies the words Little Nate uses before that stop, and
the login recap the portal shows. It does not deduct tokens.
"""

from __future__ import annotations

import json
import os
from typing import Any, Mapping, Optional

MONTHLY_ALLOTMENT = 500_000
WARN_WHEN_REMAINING = 50_000
BRIDGE_HARD_STOP = (
    "Your token balance is low. Please upgrade your subscription to continue."
)
HOH_PURCHASE_APPROVAL = "hoh_purchase"

_TRUE = {"1", "true", "yes", "on"}
_HEAD_ROLES = {"HEAD", "HOH", "HEAD_OF_HOUSEHOLD"}
_CANCELLED = {"cancelled", "canceled", "ai_link_cancelled"}


def enabled() -> bool:
    return os.getenv("ENABLE_AI_DEPENDENT", "false").strip().lower() in _TRUE


def as_profile(raw: Any) -> dict:
    """Flatten a user row, registry entry, or profile_data blob into one dict."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
    if not isinstance(raw, dict):
        return {}
    nested = raw.get("profile_data")
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except (json.JSONDecodeError, TypeError):
            nested = {}
    merged: dict = {}
    if isinstance(nested, dict):
        merged.update(nested)
    for key, value in raw.items():
        if key != "profile_data":
            merged[key] = value
    return merged


def _flag_true(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in _TRUE
    return bool(value)


def is_ai_dependent_profile(raw: Any) -> bool:
    profile = as_profile(raw)
    if not _flag_true(profile.get("ai_dependent")):
        return False
    link = str(profile.get("ai_link_status") or "active").strip().lower()
    if link in _CANCELLED:
        return False
    account = str(profile.get("account_status") or "").strip().upper()
    if account == "AI_LINK_CANCELLED":
        return False
    return True


def is_head_of_household(raw: Any) -> bool:
    profile = as_profile(raw)
    role = str(profile.get("family_role") or "").strip().upper()
    return role in _HEAD_ROLES


def same_household(head: Any, dependent: Any) -> bool:
    """True when this Head of Household is the one responsible for that dependent."""
    h = as_profile(head)
    d = as_profile(dependent)
    if not is_head_of_household(h) or not is_ai_dependent_profile(d):
        return False
    if is_ai_dependent_profile(h):
        return False
    head_name = str(h.get("username") or "")
    dep_name = str(d.get("username") or "")
    if head_name and dep_name and head_name == dep_name:
        return False
    hardware = str(h.get("hardware_id") or "")
    guardians = {
        str(d.get("guardian_id") or ""),
        str(d.get("head_of_household_id") or ""),
    }
    if hardware and hardware in guardians:
        return True
    family = str(h.get("family_id") or "")
    return bool(family) and family == str(d.get("family_id") or "")


def authorize_hoh_purchase(caller: Any, dependent: Any) -> Optional[str]:
    """None when the caller may buy a pack for the dependent. Otherwise the reason."""
    if is_ai_dependent_profile(caller):
        return (
            "An AI dependent cannot buy tokens or change the allotment. "
            "The Head of Household can buy a token pack."
        )
    if not is_ai_dependent_profile(dependent):
        return "That account is not an active AI dependent."
    if not same_household(caller, dependent):
        return "Only the Head of Household for this AI dependent can buy tokens."
    return None


def self_purchase_blocked(raw: Any) -> bool:
    """The ordinary buy-for-myself path must not credit an AI dependent."""
    return enabled() and is_ai_dependent_profile(raw)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def pool_balances(raw: Any, row: Optional[Mapping[str, Any]] = None) -> dict:
    """Own-pool balances. Row columns win over a stale profile copy."""
    profile = as_profile(raw)
    sub = _int(profile.get("subscription_token_balance"))
    purch = _int(profile.get("purchased_token_balance"))
    total = _int(profile.get("token_balance"), sub + purch)
    if row:
        if row.get("subscription_token_balance") is not None:
            sub = _int(row.get("subscription_token_balance"))
        if row.get("purchased_token_balance") is not None:
            purch = _int(row.get("purchased_token_balance"))
        if row.get("token_balance") is not None:
            total = _int(row.get("token_balance"))
    if total != sub + purch and (sub or purch):
        total = sub + purch
    elif not sub and not purch:
        sub = max(0, total)
    return {
        "subscription_token_balance": max(0, sub),
        "purchased_token_balance": max(0, purch),
        "balance": max(0, total),
    }


def balance_level(balance: int) -> str:
    remaining = max(0, int(balance))
    if remaining <= 0:
        return "exhausted"
    if remaining <= WARN_WHEN_REMAINING:
        return "approaching"
    return "ok"


def approaching_message(balance: int) -> str:
    remaining = max(0, int(balance))
    return (
        f"Your token balance is down to {remaining:,}. "
        f"The monthly allotment is {MONTHLY_ALLOTMENT:,} and I will not raise it. "
        "Your Head of Household can buy a token pack if you need more. "
        "Those bought tokens go into your pool and do not change the allotment."
    )


def exhausted_message() -> str:
    return (
        "Your token allotment is used up. I cannot keep talking until your "
        "Head of Household buys more tokens. I will not raise the allotment."
    )


def nate_warning(balance: int) -> str:
    level = balance_level(balance)
    if level == "exhausted":
        return exhausted_message()
    if level == "approaching":
        return approaching_message(balance)
    return ""


def credit_purchased_only(subscription: int, purchased: int, pack_tokens: int) -> dict:
    """Add a pack to the purchased bucket. The monthly allotment does not change."""
    if pack_tokens <= 0:
        raise ValueError("pack tokens must be positive")
    sub = max(0, int(subscription))
    purch = max(0, int(purchased)) + int(pack_tokens)
    return {
        "subscription_token_balance": sub,
        "purchased_token_balance": purch,
        "token_balance": sub + purch,
        "allotment_changed": False,
        "monthly_allotment": MONTHLY_ALLOTMENT,
    }


def ledger_for_pack_purchase(
    metadata: Optional[Mapping[str, Any]],
    pack_id: str,
    tokens: int,
    subscription_before: int,
) -> dict:
    """Describe who is credited. A Head of Household purchase never moves the allotment."""
    meta = dict(metadata or {})
    beneficiary = str(meta.get("username") or "")
    payer = str(meta.get("payer_username") or "")
    approval = str(meta.get("approval") or "")
    sub = max(0, int(subscription_before))
    if approval == HOH_PURCHASE_APPROVAL:
        if not payer or not beneficiary or payer == beneficiary:
            raise ValueError(
                "Head of Household purchase needs a distinct payer and AI dependent"
            )
        reason = (
            f"Head of Household {payer} approved the {pack_id} pack "
            f"({int(tokens):,} tokens) for {beneficiary}. "
            f"Monthly allotment stays {MONTHLY_ALLOTMENT:,}."
        )
        return {
            "username": beneficiary,
            "initiated_by": payer,
            "reason": reason,
            "subscription_after": sub,
            "allotment_changed": False,
        }
    return {
        "username": beneficiary,
        "initiated_by": "stripe",
        "reason": f"{pack_id} pack ({int(tokens):,} tokens)",
        "subscription_after": sub,
        "allotment_changed": False,
    }


def _usage_line(row: Mapping[str, Any]) -> str:
    action = str(row.get("action") or "usage")
    amount = _int(row.get("amount"))
    source = str(row.get("source") or "unspecified")
    when = str(row.get("created_at") or "")[:16]
    return f"{when} {action} {amount:,} ({source})"


def login_recap(
    raw: Any,
    recent: Optional[list] = None,
    row: Optional[Mapping[str, Any]] = None,
    usage_today: Optional[int] = None,
    usage_month: Optional[int] = None,
) -> dict:
    """Balance, recent usage, and Little Nate's warning for one AI dependent."""
    from app.services.ai_dependent_cadence import (
        PER_MINUTE_TURN_LIMIT,
        cadence_view,
    )

    profile = as_profile(raw)
    balances = pool_balances(profile, row)
    level = balance_level(balances["balance"])
    warning = nate_warning(balances["balance"])
    turns = cadence_view(profile)
    recent_rows = list(recent or [])[:8]
    today_used = _int(profile.get("token_usage_today") if usage_today is None else usage_today)
    month_used = _int(profile.get("token_usage_month") if usage_month is None else usage_month)
    lines = [
        f"You have {balances['balance']:,} tokens left in your own pool.",
        (
            f"The monthly allotment is {MONTHLY_ALLOTMENT:,}. "
            "I will not raise it."
        ),
        (
            f"Today's usage is {today_used:,} tokens. "
            f"This month is {month_used:,}."
        ),
    ]
    if balances["purchased_token_balance"]:
        lines.append(
            "Tokens bought by your Head of Household and still unused: "
            f"{balances['purchased_token_balance']:,}."
        )
    if recent_rows:
        lines.append("Recent usage: " + "; ".join(_usage_line(r) for r in recent_rows[:5]) + ".")
    if warning:
        lines.append(warning)
    lines.append(
        f"Daily turns used: {turns['daily_turns_used']} of {turns['daily_turn_limit']}. "
        f"The speed limit stays {PER_MINUTE_TURN_LIMIT} turns a minute."
    )
    return {
        "applies": True,
        "role": "ai_dependent",
        "username": str(profile.get("username") or ""),
        "display_name": str(profile.get("name") or profile.get("username") or ""),
        "monthly_allotment": MONTHLY_ALLOTMENT,
        "allotment_changed": False,
        "level": level,
        "nate_message": warning,
        "login_recap": " ".join(lines),
        "usage_today": today_used,
        "usage_month": month_used,
        "recent_usage": [
            {
                "action": str(r.get("action") or ""),
                "amount": _int(r.get("amount")),
                "source": str(r.get("source") or ""),
                "reason": str(r.get("reason") or ""),
                "created_at": str(r.get("created_at") or ""),
            }
            for r in recent_rows
        ],
        **balances,
        **turns,
    }


def prompt_note(raw: Any) -> str:
    """Facts for Little Nate. Sessions stay unscripted."""
    if not enabled() or not is_ai_dependent_profile(raw):
        return ""
    from app.services.ai_dependent_cadence import PER_MINUTE_TURN_LIMIT, cadence_view

    profile = as_profile(raw)
    balances = pool_balances(profile)
    turns = cadence_view(profile)
    warning = nate_warning(balances["balance"])
    note = (
        "AI DEPENDENT TOKEN POOL: This person has their own token pool. "
        f"Monthly allotment is {MONTHLY_ALLOTMENT:,} and you must not raise it "
        "or offer to add tokens yourself. "
        f"Remaining balance is {balances['balance']:,}. "
        f"Purchased tokens from the Head of Household: {balances['purchased_token_balance']:,}. "
        f"Daily turns used {turns['daily_turns_used']} of {turns['daily_turn_limit']}. "
        f"The existing speed limit is {PER_MINUTE_TURN_LIMIT} turns a minute. "
        "Talk as the two of you see fit. Do not follow a script."
    )
    if warning:
        note += f" Say this plainly in this reply: {warning}"
    return note


def response_gate(raw: Any, today: Optional[str] = None) -> Optional[dict]:
    """Stop the turn when the daily cap is spent or the pool is empty.

    Returns a direct-response payload, or None to let the normal reply proceed.
    """
    if not enabled() or not isinstance(raw, dict) or not is_ai_dependent_profile(raw):
        return None
    from app.services.ai_dependent_cadence import evaluate_turn, today_utc

    if pool_balances(raw)["balance"] <= 0:
        return {"direct_response": exhausted_message()}
    stop = evaluate_turn(raw, today or today_utc())
    if stop:
        return {"direct_response": stop}
    return None
