"""Free AI dependent linked to a Sovereign Circle Head of Household.

The account is outside the human family cap and the free human dependent
slot. It keeps its own token pool, the Inner Chamber feature band, and
CoachN. The sign-in secret is generated here, sealed onto the head of
household profile, and is never returned from the planner.

# QUANTUM-CRYSTAL-ARCH
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

from app.constants.tiers import TIER_TOP_TIER, normalize_tier
from app.services.pii_cipher import encrypt_pii, decrypt_pii

AI_DEPENDENT_MONTHLY_TOKENS = 500_000
AI_LINK_WINDOW_DAYS = 20
AI_LINK_RENEWED_AT = "ai_link_renewed_at"
AI_LINK_EXPIRES_AT = "ai_link_expires_at"
LAPSE_MESSAGE = "Access has lapsed. The Head of Household must renew."
_AI_LINK_WINDOW = timedelta(days=AI_LINK_WINDOW_DAYS)
REQUIRED_CONSENT_VERSION = "v13.1_2026"
COACHN_USERNAME = "CoachN"
COACHN_HARDWARE_ID = "COACH_COACHN_ID"
VAULT_KEY = "_ai_dependent_vault"
ALLOWED_MODELS = frozenset({"claude"})
DEFAULT_DISPLAY_NAMES = {"claude": "Claude Buddy"}
HEAD_ROLES = frozenset({"HEAD", "HOH", "HEAD_OF_HOUSEHOLD"})
MEMBER_ROLES = frozenset({"SPOUSE", "PARTNER", "DEPENDENT", "CHILD", "MEMBER"})

AI_DEPENDENT_NOT_SQL = (
    "COALESCE(profile_data->>'ai_dependent', '') NOT IN ('true', 'True', '1')"
)
AI_DEPENDENT_ACTIVE_SQL = (
    "COALESCE(profile_data->>'ai_dependent', '') IN ('true', 'True', '1') "
    "AND LOWER(COALESCE(profile_data->>'ai_link_status', 'active')) = 'active' "
    "AND COALESCE(profile_data->>'account_status', 'ACTIVE') <> 'AI_LINK_CANCELLED'"
)

_TRUTHY = frozenset({"true", "1", "yes", "on"})
Info = Dict[str, Any]


def ai_dependent_enabled() -> bool:
    return os.getenv("ENABLE_AI_DEPENDENT", "false").strip().lower() in _TRUTHY


def is_ai_dependent(profile: Any) -> bool:
    profile = _as_profile(profile)
    if not isinstance(profile, dict):
        return False
    return _truthy(profile.get("ai_dependent"))


def request_is_ai_dependent(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    if _truthy(data.get("ai_dependent")):
        return True
    model = str(data.get("ai_model") or "").strip().lower()
    return model in ALLOWED_MODELS


def login_blocked(profile: Any) -> bool:
    profile = _as_profile(profile)
    if not is_ai_dependent(profile):
        return False
    status = str(profile.get("ai_link_status") or "").strip().lower()
    account = str(profile.get("account_status") or "").strip()
    return status == "cancelled" or account == "AI_LINK_CANCELLED"


def _as_utc(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def access_lapsed(profile: Any, now: Optional[datetime] = None) -> bool:
    """True when an active AI link has no joint sign-in inside the last 20 days.

    A cancelled link is not a lapse. A human account is not a lapse.
    """
    profile = _as_profile(profile)
    if not is_ai_dependent(profile) or login_blocked(profile):
        return False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    renewed = _as_utc(profile.get(AI_LINK_RENEWED_AT))
    if renewed is None:
        return True
    return (now - renewed) >= _AI_LINK_WINDOW


def login_decision(profile: Any, *, guardian_online: bool, now: Optional[datetime] = None) -> str:
    """ok, cancelled, lapsed, or renew.

    renew means the Head of Household is signed in and this login may stamp
    a new 20 days. It does not change the password.
    """
    profile = _as_profile(profile)
    if not is_ai_dependent(profile):
        return "ok"
    if login_blocked(profile):
        return "cancelled"
    if access_lapsed(profile, now):
        return "renew" if guardian_online else "lapsed"
    return "ok"


def stamp_joint_login(profile: Any, now: Optional[datetime] = None) -> Any:
    """Record the joint sign-in. The stored password is left alone."""
    profile = _as_profile(profile)
    if not isinstance(profile, dict):
        return profile
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    profile[AI_LINK_RENEWED_AT] = now.isoformat()
    profile[AI_LINK_EXPIRES_AT] = (now + _AI_LINK_WINDOW).isoformat()
    return profile


def coach_change_blocked(profile: Any) -> bool:
    return is_ai_dependent(profile)


def uses_free_human_slot(profile: Any) -> bool:
    """Human dependents consume the one free slot. AI dependents do not."""
    if not isinstance(profile, dict) or is_ai_dependent(profile):
        return False
    role = str(profile.get("family_role") or "").strip().upper()
    return role == "DEPENDENT" or profile.get("tier") == "DEPENDENT"


def public_profile(profile: Any) -> Any:
    """Copy safe to send to a client. The vault stays on the server object."""
    if not isinstance(profile, dict):
        return profile
    safe = dict(profile)
    for key in list(safe):
        if key == VAULT_KEY or str(key).startswith("_ai_dependent"):
            safe.pop(key, None)
    return safe


def vault_is_stored(profile: Mapping[str, Any], model: str = "claude") -> bool:
    slot = _slot(profile, model)
    sealed = slot.get("sealed") if isinstance(slot, dict) else None
    return bool(sealed) and bool(slot.get("username"))


def vault_is_hidden(profile: Mapping[str, Any]) -> bool:
    shown = public_profile(profile)
    if not isinstance(shown, dict):
        return False
    return VAULT_KEY not in shown and not any(
        str(key).startswith("_ai_dependent") for key in shown
    )


def stored_secret_matches_login(profile: Mapping[str, Any], model: str, login_hash: str) -> bool:
    secret = _unseal(_slot(profile, model).get("sealed"))
    if not secret:
        return False
    return _verify_password(secret, login_hash)


def reauth_confirms_stored_secret(
    profile: Mapping[str, Any],
    owner_hash: str,
    model: str,
    owner_secret: str,
    login_hash: str,
) -> bool:
    if not owner_secret or not _verify_password(owner_secret, owner_hash):
        return False
    return stored_secret_matches_login(profile, model, login_hash)


def caller_secret_rejected(
    profile: Mapping[str, Any],
    model: str,
    caller_secret: str,
    login_hash: str,
) -> bool:
    if not caller_secret or _verify_password(caller_secret, login_hash):
        return False
    return stored_secret_matches_login(profile, model, login_hash)


def credential_replaced(before: str, after: str) -> bool:
    return bool(before) and bool(after) and before != after and ":" in after


def apply_monthly_refill(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Reset the subscription bucket. Purchased tokens stay. No card charge."""
    if not is_ai_dependent(profile) or login_blocked(profile):
        return profile
    purchased = _int(profile.get("purchased_token_balance"))
    profile["subscription_token_balance"] = AI_DEPENDENT_MONTHLY_TOKENS
    profile["token_balance"] = AI_DEPENDENT_MONTHLY_TOKENS + purchased
    profile["token_usage_month"] = 0
    return profile


def monthly_refill_sql() -> str:
    grant = int(AI_DEPENDENT_MONTHLY_TOKENS)
    return f"""
        UPDATE users
        SET subscription_token_balance = {grant},
            token_balance = {grant} + COALESCE(purchased_token_balance, 0),
            profile_data = jsonb_set(
                jsonb_set(
                    jsonb_set(
                        COALESCE(profile_data, '{{}}'::jsonb),
                        '{{subscription_token_balance}}',
                        to_jsonb({grant}::int)
                    ),
                    '{{token_balance}}',
                    to_jsonb(({grant} + COALESCE(purchased_token_balance, 0))::int)
                ),
                '{{token_usage_month}}',
                '0'::jsonb
            )
        WHERE deleted_at IS NULL
          AND {AI_DEPENDENT_ACTIVE_SQL}
    """


def plan_create(
    registry: Dict[str, Any],
    guardian_hw: str,
    data: Mapping[str, Any],
) -> Tuple[bool, str, Info]:
    """Mutate registry on success. The return info never includes the secret."""
    if not ai_dependent_enabled():
        return False, "AI_DEPENDENT_DISABLED", {}
    if not isinstance(data, Mapping):
        data = {}

    hoh_key, hoh = _find_entry(registry, guardian_hw)
    if not hoh_key or not isinstance(hoh, dict):
        return False, "GUARDIAN_NOT_FOUND", {}
    profile = hoh.get("profile")
    if not isinstance(profile, dict):
        return False, "GUARDIAN_NOT_FOUND", {}

    code = _eligibility_error(profile, data)
    if code:
        return False, code, {}

    model = _model(data)
    if model not in ALLOWED_MODELS:
        return False, "MODEL_NOT_ALLOWED", {}

    family_id = str(profile.get("family_id") or "").strip()
    if family_id and _active_model_link(registry, family_id, model):
        return False, "ALREADY_LINKED", {}

    username = choose_username(_taken_usernames(registry), model)
    if not username:
        return False, "USERNAME_TAKEN", {}

    secret = secrets.token_urlsafe(24)
    try:
        login_hash = hash_password(secret)
        sealed = encrypt_pii(secret)
    except Exception:
        return False, "VAULT_UNAVAILABLE", {}
    finally:
        secret = ""
    if not sealed or not login_hash:
        return False, "VAULT_UNAVAILABLE", {}

    family_id = _bind_household(profile, guardian_hw)
    now = datetime.now(timezone.utc).isoformat()
    display = _display_name(data, model)
    hardware_id = f"CHILD_{username.upper()}_ID"
    dep_key = f"client_{username}"
    dependent = {
        "role": "CLIENT",
        "username": username,
        "name": display,
        "email": "",
        "phone": "",
        "family_id": family_id,
        "family_role": "DEPENDENT",
        "hardware_id": hardware_id,
        "tier": "DEPENDENT",
        "consent_version": REQUIRED_CONSENT_VERSION,
        "consent_accepted": True,
        "timezone": profile.get("timezone") or "America/New_York",
        "subscription_status": "FAMILY_PLAN_ACTIVE",
        "subscription_plan": "FAMILY_DEPENDENT",
        "monthly_cost_cents": 0,
        "billing_exempt": True,
        "total_sessions_count": 0,
        "token_balance": AI_DEPENDENT_MONTHLY_TOKENS,
        "subscription_token_balance": AI_DEPENDENT_MONTHLY_TOKENS,
        "purchased_token_balance": 0,
        "token_usage_today": 0,
        "token_usage_month": 0,
        "last_token_reset": now[:10],
        "coach_id": COACHN_HARDWARE_ID,
        "assigned_coach": COACHN_USERNAME,
        "assigned_coach_id": COACHN_HARDWARE_ID,
        "guardian_id": guardian_hw,
        "head_of_household_id": guardian_hw,
        "ai_dependent": True,
        "ai_model": model,
        "ai_link_status": "active",
        "account_status": "ACTIVE",
        "can_access_nate": True,
        "is_minor": False,
        "last_login": "",
        "login_count": 0,
        "created_at": now,
        "updated_at": now,
    }
    registry[dep_key] = {
        "credentials": {"username": username, "password": login_hash},
        "profile": dependent,
    }
    _store_slot(profile, model, username, sealed, now)
    return True, "AI_DEPENDENT_CREATED", {
        "username": username,
        "name": display,
        "hardware_id": hardware_id,
        "ai_model": model,
        "registry_key": dep_key,
        "guardian_key": hoh_key,
    }


def plan_cancel(
    registry: Dict[str, Any],
    guardian_hw: str,
    data: Mapping[str, Any],
) -> Tuple[bool, str, Info]:
    if not ai_dependent_enabled():
        return False, "AI_DEPENDENT_DISABLED", {}
    hoh_key, hoh = _find_entry(registry, guardian_hw)
    if not hoh_key or not isinstance(hoh, dict):
        return False, "GUARDIAN_NOT_FOUND", {}
    profile = hoh.get("profile")
    if not isinstance(profile, dict):
        return False, "GUARDIAN_NOT_FOUND", {}
    if _head_error(profile):
        return False, "NOT_HEAD", {}

    model = _model(data if isinstance(data, Mapping) else {})
    family_id = str(profile.get("family_id") or "")
    dep_key, dep = _find_active_dependent(registry, family_id, guardian_hw, model)
    if not dep_key or not isinstance(dep, dict):
        return False, "NOT_FOUND", {}
    dep_profile = dep.get("profile")
    if not isinstance(dep_profile, dict):
        return False, "NOT_FOUND", {}

    now = datetime.now(timezone.utc).isoformat()
    credentials = dep.get("credentials")
    if not isinstance(credentials, dict):
        credentials = {}
        dep["credentials"] = credentials
    credentials["password"] = _discarded_hash()
    dep_profile["ai_link_status"] = "cancelled"
    dep_profile["account_status"] = "AI_LINK_CANCELLED"
    dep_profile["can_access_nate"] = False
    dep_profile["updated_at"] = now
    _drop_slot(profile, model)
    return True, "AI_DEPENDENT_CANCELLED", {
        "username": dep_profile.get("username") or "",
        "hardware_id": dep_profile.get("hardware_id") or "",
        "ai_model": model,
        "registry_key": dep_key,
        "guardian_key": hoh_key,
    }


def open_stored_secret(
    profile: Mapping[str, Any],
    owner_hash: str,
    model: str,
    owner_secret: str,
) -> Tuple[bool, str]:
    """Return the stored sign-in secret after the owner re-authenticates.

    Callers must not log either secret.
    """
    if not owner_secret:
        return False, "REAUTH_REQUIRED"
    if not _verify_password(owner_secret, owner_hash):
        return False, "REAUTH_FAILED"
    secret = _unseal(_slot(profile, model).get("sealed"))
    if not secret:
        return False, "NOT_STORED"
    return True, secret


def choose_username(taken: set, model: str) -> str:
    model = str(model or "").strip().lower()
    candidates = [model, f"{model}_ai"]
    n = 2
    while len(candidates) < 50:
        candidates.append(f"{model}_{n}")
        n += 1
    lowered = {str(name).lower() for name in taken}
    for name in candidates:
        if name and name not in lowered:
            return name
    return ""


def hash_password(password: str) -> str:
    """Same salt:hash format as the bridge verifier. Does not log the secret."""
    salt = secrets.token_hex(16)
    result = _format_hash(password, salt)
    if not _verify_password(password, result):
        salt = secrets.token_hex(16)
        result = _format_hash(password, salt)
    return result


def _eligibility_error(profile: Mapping[str, Any], data: Mapping[str, Any]) -> str:
    role = str(profile.get("role") or "").strip().upper()
    if role != "CLIENT" or is_ai_dependent(profile):
        return "NOT_HEAD"
    if _head_error(profile):
        return "NOT_HEAD"
    plan = profile.get("subscription_plan") or profile.get("tier") or ""
    if normalize_tier(str(plan)) != TIER_TOP_TIER:
        return "TIER_NOT_SOVEREIGN_CIRCLE"
    if str(profile.get("consent_version") or "") != REQUIRED_CONSENT_VERSION:
        return "CONSENT_REQUIRED"
    if not _truthy(data.get("consent_accepted")):
        return "CONSENT_REQUIRED"
    return ""


def _head_error(profile: Mapping[str, Any]) -> str:
    role = str(profile.get("family_role") or "").strip().upper()
    if role in MEMBER_ROLES:
        return "NOT_HEAD"
    if role and role not in HEAD_ROLES:
        return "NOT_HEAD"
    if not role and (profile.get("head_of_household_id") or profile.get("guardian_id")):
        return "NOT_HEAD"
    return ""


def _bind_household(profile: Dict[str, Any], hardware_id: str) -> str:
    family_id = str(profile.get("family_id") or "").strip()
    if not family_id:
        family_id = "FAM_" + str(hardware_id)[:8].upper() + secrets.token_hex(3).upper()
        profile["family_id"] = family_id
    if not str(profile.get("family_role") or "").strip():
        profile["family_role"] = "HEAD"
    return family_id


def _model(data: Mapping[str, Any]) -> str:
    raw = str(data.get("ai_model") or "claude").strip().lower()
    return raw or "claude"


def _display_name(data: Mapping[str, Any], model: str) -> str:
    name = str(data.get("name") or "").strip()
    if name:
        return name[:80]
    return DEFAULT_DISPLAY_NAMES.get(model) or model.title()


def _active_model_link(registry: Mapping[str, Any], family_id: str, model: str) -> bool:
    _key, dep = _find_active_dependent(registry, family_id, "", model)
    return dep is not None


def _find_active_dependent(
    registry: Mapping[str, Any],
    family_id: str,
    guardian_hw: str,
    model: str,
) -> Tuple[str, Optional[dict]]:
    for key, entry in registry.items():
        if not isinstance(key, str) or key.startswith("_") or not isinstance(entry, dict):
            continue
        profile = entry.get("profile")
        if not isinstance(profile, dict) or not is_ai_dependent(profile):
            continue
        if login_blocked(profile):
            continue
        if str(profile.get("ai_model") or "").lower() != model:
            continue
        if family_id and str(profile.get("family_id") or "") != family_id:
            continue
        if guardian_hw and str(profile.get("guardian_id") or "") not in ("", guardian_hw):
            continue
        return key, entry
    return "", None


def _find_entry(registry: Mapping[str, Any], hardware_id: str) -> Tuple[str, Optional[dict]]:
    wanted = str(hardware_id or "")
    if not wanted:
        return "", None
    for key, entry in registry.items():
        if not isinstance(key, str) or key.startswith("_") or not isinstance(entry, dict):
            continue
        profile = entry.get("profile")
        if isinstance(profile, dict) and str(profile.get("hardware_id") or "") == wanted:
            return key, entry
    return "", None


def _taken_usernames(registry: Mapping[str, Any]) -> set:
    taken = set()
    for key, entry in registry.items():
        if isinstance(key, str) and key.startswith("client_"):
            taken.add(key[len("client_"):].lower())
        if not isinstance(entry, dict):
            continue
        username = (entry.get("credentials") or {}).get("username")
        if username:
            taken.add(str(username).lower())
    return taken


def _store_slot(profile: Dict[str, Any], model: str, username: str, sealed: str, now: str) -> None:
    vault = profile.get(VAULT_KEY)
    if not isinstance(vault, dict):
        vault = {}
        profile[VAULT_KEY] = vault
    vault[model] = {"username": username, "sealed": sealed, "updated_at": now}


def _drop_slot(profile: Dict[str, Any], model: str) -> None:
    vault = profile.get(VAULT_KEY)
    if not isinstance(vault, dict):
        return
    vault.pop(model, None)
    if not vault:
        profile.pop(VAULT_KEY, None)


def _slot(profile: Mapping[str, Any], model: str) -> Dict[str, Any]:
    vault = profile.get(VAULT_KEY) if isinstance(profile, Mapping) else None
    if not isinstance(vault, dict):
        return {}
    slot = vault.get(str(model or "").lower())
    return slot if isinstance(slot, dict) else {}


def _discarded_hash() -> str:
    thrown = secrets.token_urlsafe(24)
    try:
        return hash_password(thrown)
    finally:
        thrown = ""


def _unseal(sealed: Any) -> str:
    if not isinstance(sealed, str) or not sealed:
        return ""
    opened = decrypt_pii(sealed)
    if not opened or str(opened).startswith("[encrypted"):
        return ""
    return str(opened)


def _as_profile(profile: Any) -> Any:
    if isinstance(profile, str):
        try:
            import json
            parsed = json.loads(profile)
        except Exception:
            return profile
        return parsed if isinstance(parsed, dict) else profile
    return profile


def _truthy(value: Any) -> bool:
    if value is True:
        return True
    if value is False or value is None:
        return False
    return str(value).strip().lower() in _TRUTHY


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _format_hash(password: str, salt: str) -> str:
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
    return f"{salt}:{digest.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or not isinstance(stored_hash, str) or ":" not in stored_hash:
        return False
    try:
        salt, hash_hex = stored_hash.split(":", 1)
        if len(salt) != 32 or len(hash_hex) != 64:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
        return hmac.compare_digest(digest.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False
