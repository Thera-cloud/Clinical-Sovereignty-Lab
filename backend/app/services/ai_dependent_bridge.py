"""Bridge-side save path for an AI dependent. Secrets stay out of logs.

# QUANTUM-CRYSTAL-ARCH
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Tuple

from app.services.ai_dependent import (
    open_stored_secret,
    plan_cancel,
    plan_create,
    public_profile,
)

logger = logging.getLogger(__name__)

_SAFE_INFO = ("username", "name", "hardware_id", "ai_model")


async def create_ai_dependent_for_guardian(
    guardian_hw: str,
    data: Mapping[str, Any],
) -> Tuple[bool, str, Dict[str, Any]]:
    bridge = _bridge()
    registry = bridge.load_registry()
    hoh_key, before = _snapshot(registry, guardian_hw)
    ok, code, info = plan_create(registry, guardian_hw, data or {})
    if not ok:
        _restore(registry, hoh_key, before)
        return False, code, {}
    saved = await _save(bridge, registry, info)
    if not saved:
        _restore(registry, hoh_key, before)
        registry.pop(info.get("registry_key") or "", None)
        return False, "SAVE_ERROR", {}
    _after_create(bridge, info)
    return True, code, _safe(info)


async def cancel_ai_dependent_for_guardian(
    guardian_hw: str,
    data: Mapping[str, Any],
) -> Tuple[bool, str, Dict[str, Any]]:
    bridge = _bridge()
    registry = bridge.load_registry()
    hoh_key, before = _snapshot(registry, guardian_hw)
    links = _snapshot_links(registry, guardian_hw)
    ok, code, info = plan_cancel(registry, guardian_hw, data or {})
    if not ok:
        _restore(registry, hoh_key, before)
        _restore_links(registry, links)
        return False, code, {}
    saved = await _save(bridge, registry, info)
    if not saved:
        _restore(registry, hoh_key, before)
        _restore_links(registry, links)
        return False, "SAVE_ERROR", {}
    _drop_sessions(bridge, str(info.get("hardware_id") or ""))
    return True, code, _safe(info)


async def handle_ai_dependent_ws(websocket, message_type: str, data: Mapping[str, Any], current_profile: Mapping[str, Any]) -> None:
    guardian_hw = str((current_profile or {}).get("hardware_id") or "")
    payload = data or {}
    try:
        if message_type == "create_ai_dependent":
            ok, code, info = await create_ai_dependent_for_guardian(guardian_hw, payload)
            await _send(websocket, {
                "type": "ai_dependent_created" if ok else "error",
                "message": code,
                **info,
            })
            return
        if message_type == "cancel_ai_dependent":
            ok, code, info = await cancel_ai_dependent_for_guardian(guardian_hw, payload)
            await _send(websocket, {
                "type": "ai_dependent_cancelled" if ok else "error",
                "message": code,
                **info,
            })
            return
        if message_type == "reveal_ai_dependent_credential":
            await _reveal(websocket, guardian_hw, payload)
            return
        await _send(websocket, {"type": "error", "message": "UNKNOWN_AI_DEPENDENT_ACTION"})
    except Exception as exc:
        logger.warning("ai dependent message failed type=%s err=%s", message_type, type(exc).__name__)
        await _send(websocket, {"type": "error", "message": "AI_DEPENDENT_FAILED"})


def _bridge():
    import app.websocket.bridge_server as bridge
    return bridge


def _snapshot(registry: Dict[str, Any], guardian_hw: str):
    for key, entry in registry.items():
        if not isinstance(key, str) or key.startswith("_") or not isinstance(entry, dict):
            continue
        profile = entry.get("profile")
        if isinstance(profile, dict) and str(profile.get("hardware_id") or "") == str(guardian_hw):
            import copy
            return key, copy.deepcopy(profile)
    return "", None


def _restore(registry: Dict[str, Any], key: str, before: Any) -> None:
    if key and before is not None and isinstance(registry.get(key), dict):
        registry[key]["profile"] = before


def _snapshot_links(registry: Dict[str, Any], guardian_hw: str) -> Dict[str, Any]:
    import copy
    from app.services.ai_dependent import is_ai_dependent

    saved: Dict[str, Any] = {}
    for key, entry in registry.items():
        if not isinstance(key, str) or key.startswith("_") or not isinstance(entry, dict):
            continue
        profile = entry.get("profile")
        if not isinstance(profile, dict) or not is_ai_dependent(profile):
            continue
        if str(profile.get("guardian_id") or "") != str(guardian_hw):
            continue
        saved[key] = copy.deepcopy(entry)
    return saved


def _restore_links(registry: Dict[str, Any], saved: Dict[str, Any]) -> None:
    for key, entry in saved.items():
        registry[key] = entry


async def _save(bridge, registry, info: Mapping[str, Any]) -> bool:
    keys = [info.get("registry_key"), info.get("guardian_key")]
    changed = [str(key) for key in keys if key]
    return bool(await bridge.save_registry_async(registry, changed_keys=changed or None))


def _after_create(bridge, info: Mapping[str, Any]) -> None:
    username = str(info.get("username") or "")
    hardware_id = str(info.get("hardware_id") or "")
    try:
        (bridge.VAULT_ROOT / "Clients" / hardware_id).mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.warning("ai dependent vault dir skipped user=%s", username)
    try:
        bridge.MetricsEngine(bridge.VAULT_ROOT).initialize_metrics({
            "hardware_id": hardware_id,
            "role": "CLIENT",
        })
    except Exception:
        logger.warning("ai dependent metrics skipped user=%s", username)
    try:
        bridge._mark_account_created(
            bridge.db_pool,
            username,
            created_via="ws_ai_dependent",
            role="CLIENT",
            tier="DEPENDENT",
            hardware_id=hardware_id,
            metadata={"ai_model": info.get("ai_model") or "", "family_role": "DEPENDENT"},
        )
    except Exception:
        logger.warning("ai dependent audit mark skipped user=%s", username)


def _drop_sessions(bridge, hardware_id: str) -> None:
    if not hardware_id:
        return
    import asyncio
    socket = bridge.connected_clients.get(hardware_id)
    if socket is not None:
        try:
            asyncio.get_running_loop().create_task(socket.close())
        except RuntimeError:
            logger.warning("ai dependent socket close skipped hw=%s", hardware_id[:8])
    stale = []
    for token, entry in list(bridge.ACTIVE_TOKENS.items()):
        profile = (entry or {}).get("profile") or {}
        if isinstance(profile, dict) and profile.get("hardware_id") == hardware_id:
            stale.append(token)
    for token in stale:
        try:
            bridge._revoke_token(token)
        except Exception:
            logger.warning("ai dependent token revoke skipped")


async def _reveal(websocket, guardian_hw: str, data: Mapping[str, Any]) -> None:
    bridge = _bridge()
    registry = bridge.load_registry()
    _key, entry = _entry_for(registry, guardian_hw)
    if not isinstance(entry, dict):
        await _send(websocket, {"type": "error", "message": "GUARDIAN_NOT_FOUND"})
        return
    profile = entry.get("profile") if isinstance(entry.get("profile"), dict) else {}
    owner_hash = str((entry.get("credentials") or {}).get("password") or "")
    model = str(data.get("ai_model") or "claude").strip().lower()
    ok, opened = open_stored_secret(
        profile,
        owner_hash,
        model,
        str(data.get("current_password") or ""),
    )
    if not ok:
        await _send(websocket, {"type": "error", "message": opened})
        return
    slot_name = ""
    vault = profile.get("_ai_dependent_vault") if isinstance(profile, dict) else None
    if isinstance(vault, dict) and isinstance(vault.get(model), dict):
        slot_name = str(vault[model].get("username") or "")
    await _send(websocket, {
        "type": "ai_dependent_credential",
        "username": slot_name,
        "ai_model": model,
        "password": opened,
    })


def _entry_for(registry, guardian_hw: str):
    for key, entry in registry.items():
        if not isinstance(entry, dict):
            continue
        profile = entry.get("profile")
        if isinstance(profile, dict) and str(profile.get("hardware_id") or "") == str(guardian_hw):
            return key, entry
    return "", None


def _safe(info: Mapping[str, Any]) -> Dict[str, Any]:
    return {key: info.get(key) for key in _SAFE_INFO if info.get(key)}


async def _send(websocket, payload: Dict[str, Any]) -> None:
    import json
    body = dict(payload)
    if "profile" in body:
        body["profile"] = public_profile(body["profile"])
    await websocket.send(json.dumps(body))
