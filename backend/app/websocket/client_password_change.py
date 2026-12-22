"""Logged-in client password change with email or phone second-factor approval."""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import secrets
from typing import Any, Callable, Dict, Optional, Tuple

CODE_TTL_MINUTES = 10
MAX_ATTEMPTS = 5
MIN_PASSWORD_LEN = 6

_PENDING_KEYS = (
    "password_change_code_hash",
    "password_change_expires",
    "password_change_attempts",
    "password_change_new_hash",
    "password_change_channel",
)

_RATE: Dict[str, list] = {}
_RATE_WINDOW_S = 600
_RATE_MAX = 3


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _codes_match(code: str, stored_hash: str) -> bool:
    if not code or not stored_hash:
        return False
    return hmac.compare_digest(_hash_code(code), stored_hash)


def _rate_limited(key: str) -> bool:
    now = datetime.datetime.now().timestamp()
    times = [t for t in _RATE.get(key, []) if now - t < _RATE_WINDOW_S]
    if len(times) >= _RATE_MAX:
        _RATE[key] = times
        return True
    times.append(now)
    _RATE[key] = times
    return False


def _clear_pending(prof: Dict[str, Any]) -> None:
    for key in _PENDING_KEYS:
        prof.pop(key, None)


def _normalize_phone(raw: str) -> str:
    phone = str(raw or "").strip().replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if phone and not phone.startswith("+"):
        phone = "+1" + phone
    return phone


def _find_entry(
    registry: Dict[str, Any],
    username: str = "",
    hardware_id: str = "",
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    want_user = (username or "").strip().lower()
    want_hw = (hardware_id or "").strip()
    if not want_user and not want_hw:
        return None, None
    for key, entry in registry.items():
        creds = entry.get("credentials", {}) or {}
        prof = entry.get("profile", {}) or {}
        stored = (creds.get("username") or prof.get("username") or "").strip().lower()
        stored_hw = str(prof.get("hardware_id") or "").strip()
        if want_user and stored == want_user:
            return key, entry
        if want_hw and stored_hw and stored_hw == want_hw:
            return key, entry
    return None, None


def _mask_email(email: str) -> str:
    email = (email or "").strip()
    if "@" not in email:
        return "your email"
    name, domain = email.split("@", 1)
    shown = name[:1] + "***" if name else "***"
    return f"{shown}@{domain}"


def _mask_phone(phone: str) -> str:
    digits = "".join(ch for ch in phone if ch.isdigit())
    if len(digits) < 4:
        return "your phone"
    return f"***-***-{digits[-4:]}"


async def _send(websocket, payload: Dict[str, Any]) -> None:
    await websocket.send(json.dumps(payload))


async def handle_client_password_change(
    websocket,
    data: Dict[str, Any],
    current_profile: Optional[Dict[str, Any]],
    *,
    load_registry: Callable[[], Dict[str, Any]],
    save_registry_async: Callable,
    hash_password: Callable[[str], str],
    verify_password: Callable[[str, str], bool],
    notification_system: Any,
) -> None:
    msg_type = (data.get("type") or "").strip()
    if not current_profile:
        await _send(websocket, {"type": "error", "message": "Sign in required"})
        return
    role = str(current_profile.get("role") or "").upper()
    if role != "CLIENT":
        await _send(websocket, {"type": "error", "message": "Password change is available on client accounts"})
        return
    username = str(current_profile.get("username") or "").strip()
    hardware_id = str(current_profile.get("hardware_id") or "").strip()
    if not username and not hardware_id:
        await _send(websocket, {"type": "error", "message": "Account not found"})
        return

    if msg_type == "client_password_change_request":
        await _request_change(
            websocket, data, username, hardware_id,
            load_registry=load_registry,
            save_registry_async=save_registry_async,
            hash_password=hash_password,
            verify_password=verify_password,
            notification_system=notification_system,
        )
        return
    if msg_type == "client_password_change_confirm":
        await _confirm_change(
            websocket, data, username, hardware_id,
            load_registry=load_registry,
            save_registry_async=save_registry_async,
            verify_password=verify_password,
        )
        return
    await _send(websocket, {"type": "error", "message": "Unknown password change request"})


async def _request_change(
    websocket,
    data: Dict[str, Any],
    username: str,
    hardware_id: str,
    *,
    load_registry,
    save_registry_async,
    hash_password,
    verify_password,
    notification_system,
) -> None:
    current_password = str(data.get("current_password") or "")
    new_password = str(data.get("new_password") or "")
    channel = str(data.get("channel") or "").strip().lower()
    if channel not in ("email", "phone"):
        await _send(websocket, {"type": "error", "message": "Choose email or phone for approval"})
        return
    if not current_password or not new_password:
        await _send(websocket, {"type": "error", "message": "Current password and new password are required"})
        return
    if len(new_password) < MIN_PASSWORD_LEN:
        await _send(websocket, {"type": "error", "message": "Password must be at least 6 characters"})
        return
    if current_password == new_password:
        await _send(websocket, {"type": "error", "message": "New password must be different"})
        return
    rate_key = (username or hardware_id or "").lower()
    if _rate_limited(f"pwchange:{rate_key}"):
        await _send(websocket, {"type": "error", "message": "Too many password change requests. Try again later."})
        return

    registry = load_registry()
    key, entry = _find_entry(registry, username, hardware_id)
    if not key or not entry:
        await _send(websocket, {"type": "error", "message": "Account not found"})
        return
    creds = entry.get("credentials", {}) or {}
    stored_hash = str(creds.get("password") or "")
    if not verify_password(current_password, stored_hash):
        await _send(websocket, {"type": "error", "message": "Current password is incorrect"})
        return

    prof = entry.get("profile", {}) or {}
    email = str(prof.get("email") or "").strip()
    phone = _normalize_phone(str(prof.get("phone") or ""))
    account_name = str(creds.get("username") or prof.get("username") or username)
    if channel == "email" and (not email or "@" not in email):
        await _send(websocket, {"type": "error", "message": "No email is on file for this account"})
        return
    if channel == "phone" and len(phone) < 10:
        await _send(websocket, {"type": "error", "message": "No phone number is on file for this account"})
        return

    code = f"{secrets.randbelow(1000000):06d}"
    _clear_pending(prof)
    prof["password_change_code_hash"] = _hash_code(code)
    prof["password_change_expires"] = (
        datetime.datetime.now() + datetime.timedelta(minutes=CODE_TTL_MINUTES)
    ).isoformat()
    prof["password_change_attempts"] = 0
    prof["password_change_new_hash"] = hash_password(new_password)
    prof["password_change_channel"] = channel
    entry["profile"] = prof
    saved = await save_registry_async(registry, changed_keys=[key])
    if not saved:
        await _send(websocket, {"type": "error", "message": "Could not start password change. Try again."})
        return

    sent = False
    try:
        if channel == "email":
            sent = await notification_system.send_password_change_code_email(email, code, account_name)
            destination = _mask_email(email)
        else:
            sent = await notification_system.send_password_change_sms(phone, code)
            destination = _mask_phone(phone)
    except Exception:
        sent = False
    if not sent:
        _clear_pending(prof)
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        await _send(websocket, {"type": "error", "message": "Approval code could not be sent. Try again."})
        return

    await _send(websocket, {
        "type": "client_password_change_code_sent",
        "channel": channel,
        "destination": destination,
        "message": f"Approval code sent to {destination}",
    })


async def _confirm_change(
    websocket,
    data: Dict[str, Any],
    username: str,
    hardware_id: str,
    *,
    load_registry,
    save_registry_async,
    verify_password,
) -> None:
    code = str(data.get("code") or "").strip()
    if not code or len(code) != 6 or not code.isdigit():
        await _send(websocket, {"type": "error", "message": "Enter the 6-digit approval code"})
        return

    registry = load_registry()
    key, entry = _find_entry(registry, username, hardware_id)
    if not key or not entry:
        await _send(websocket, {"type": "error", "message": "Account not found"})
        return
    prof = entry.get("profile", {}) or {}
    stored_hash = str(prof.get("password_change_code_hash") or "")
    new_hash = str(prof.get("password_change_new_hash") or "")
    expires = str(prof.get("password_change_expires") or "")
    attempts = int(prof.get("password_change_attempts") or 0)

    if not stored_hash or not new_hash or not expires:
        await _send(websocket, {"type": "error", "message": "No active password change. Request a new code."})
        return
    if attempts >= MAX_ATTEMPTS:
        _clear_pending(prof)
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        await _send(websocket, {"type": "error", "message": "Too many failed attempts. Request a new code."})
        return
    try:
        exp_dt = datetime.datetime.fromisoformat(expires)
    except Exception:
        _clear_pending(prof)
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        await _send(websocket, {"type": "error", "message": "Approval code expired. Request a new one."})
        return
    if datetime.datetime.now() > exp_dt:
        _clear_pending(prof)
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        await _send(websocket, {"type": "error", "message": "Approval code expired. Request a new one."})
        return
    if not _codes_match(code, stored_hash):
        prof["password_change_attempts"] = attempts + 1
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        remaining = MAX_ATTEMPTS - (attempts + 1)
        await _send(websocket, {"type": "error", "message": f"Invalid code. {remaining} attempts remaining."})
        return
    if ":" not in new_hash:
        _clear_pending(prof)
        entry["profile"] = prof
        await save_registry_async(registry, changed_keys=[key])
        await _send(websocket, {"type": "error", "message": "Password update failed. Try again."})
        return
    creds = entry.get("credentials", {}) or {}
    creds["password"] = new_hash
    entry["credentials"] = creds
    _clear_pending(prof)
    prof.pop("force_password_reset", None)
    entry["profile"] = prof
    saved = await save_registry_async(registry, changed_keys=[key])
    if not saved:
        await _send(websocket, {"type": "error", "message": "Password update failed. Try again."})
        return
    await _send(websocket, {
        "type": "client_password_change_success",
        "message": "Password updated.",
    })
