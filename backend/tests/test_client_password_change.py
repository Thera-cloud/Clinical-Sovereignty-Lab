"""Logged-in client password change requires current password plus email or phone code."""
import asyncio
import hashlib
import secrets
from pathlib import Path

from app.services.ai_dependent import public_profile
from app.websocket.client_password_change import handle_client_password_change

ROOT = Path(__file__).resolve().parents[2]


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
    return f"{salt}:{hashed.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or ":" not in stored_hash:
        return False
    salt, expected = stored_hash.split(":", 1)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000)
    return hashed.hex() == expected


class FakeSocket:
    def __init__(self):
        self.sent = []

    async def send(self, raw):
        self.sent.append(raw)


class FakeNotify:
    def __init__(self, ok=True):
        self.ok = ok
        self.email_codes = []
        self.sms_codes = []

    async def send_password_change_code_email(self, to_email, code, username=""):
        self.email_codes.append(code)
        return self.ok

    async def send_password_change_sms(self, to_phone, code):
        self.sms_codes.append(code)
        return self.ok


def _registry(password="oldpass1", email="client@example.com", phone="5551234567"):
    return {
        "client_pat": {
            "credentials": {"username": "pat", "password": hash_password(password)},
            "profile": {
                "username": "pat",
                "role": "CLIENT",
                "email": email,
                "phone": phone,
            },
        }
    }


def _run(coro):
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError("closed")
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def test_request_rejects_wrong_current_password():
    registry = _registry()
    sock = FakeSocket()
    notify = FakeNotify()

    async def save(reg, changed_keys=None):
        return True

    _run(handle_client_password_change(
        sock,
        {
            "type": "client_password_change_request",
            "current_password": "wrong",
            "new_password": "newpass1",
            "channel": "email",
        },
        {"username": "pat", "role": "CLIENT"},
        load_registry=lambda: registry,
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert "incorrect" in sock.sent[-1]
    assert notify.email_codes == []


def test_email_code_then_confirm_updates_password():
    registry = _registry()
    sock = FakeSocket()
    notify = FakeNotify()

    async def save(reg, changed_keys=None):
        return True

    _run(handle_client_password_change(
        sock,
        {
            "type": "client_password_change_request",
            "current_password": "oldpass1",
            "new_password": "newpass1",
            "channel": "email",
        },
        {"username": "pat", "role": "CLIENT"},
        load_registry=lambda: registry,
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert "client_password_change_code_sent" in sock.sent[-1]
    code = notify.email_codes[-1]
    stored = registry["client_pat"]["profile"]["password_change_code_hash"]
    assert stored == hashlib.sha256(code.encode()).hexdigest()
    assert "password_change_code" not in registry["client_pat"]["profile"]

    sock.sent.clear()
    _run(handle_client_password_change(
        sock,
        {"type": "client_password_change_confirm", "code": code},
        {"username": "pat", "role": "CLIENT"},
        load_registry=lambda: registry,
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert "client_password_change_success" in sock.sent[-1]
    assert verify_password("newpass1", registry["client_pat"]["credentials"]["password"])
    assert "password_change_code_hash" not in registry["client_pat"]["profile"]


def test_phone_channel_sends_sms_and_wrong_code_fails():
    registry = _registry()
    sock = FakeSocket()
    notify = FakeNotify()

    async def save(reg, changed_keys=None):
        return True

    _run(handle_client_password_change(
        sock,
        {
            "type": "client_password_change_request",
            "current_password": "oldpass1",
            "new_password": "newpass1",
            "channel": "phone",
        },
        {"username": "pat", "role": "CLIENT"},
        load_registry=lambda: registry,
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert notify.sms_codes
    sock.sent.clear()
    _run(handle_client_password_change(
        sock,
        {"type": "client_password_change_confirm", "code": "000000"},
        {"username": "pat", "role": "CLIENT"},
        load_registry=lambda: registry,
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert "Invalid code" in sock.sent[-1]
    assert verify_password("oldpass1", registry["client_pat"]["credentials"]["password"])


def test_coach_cannot_use_client_password_change():
    sock = FakeSocket()
    notify = FakeNotify()

    async def save(reg, changed_keys=None):
        return True

    _run(handle_client_password_change(
        sock,
        {
            "type": "client_password_change_request",
            "current_password": "oldpass1",
            "new_password": "newpass1",
            "channel": "email",
        },
        {"username": "CoachN", "role": "COACH"},
        load_registry=lambda: {},
        save_registry_async=save,
        hash_password=hash_password,
        verify_password=verify_password,
        notification_system=notify,
    ))
    assert "client accounts" in sock.sent[-1]


def test_public_profile_hides_pending_password_change_fields():
    shown = public_profile({
        "username": "pat",
        "password_change_code_hash": "abc",
        "password_change_new_hash": "salt:hash",
        "password_change_channel": "email",
    })
    assert "password_change_code_hash" not in shown
    assert "password_change_new_hash" not in shown
    assert shown["username"] == "pat"


def test_settings_and_bridge_wire_client_password_change():
    settings = (ROOT / "mobile" / "lib" / "screens" / "settings_screen.dart").read_text(encoding="utf-8")
    assert "Change Password" in settings
    assert "client_password_change_request" in settings
    assert "client_password_change_confirm" in settings
    bridge = (ROOT / "backend" / "app" / "websocket" / "bridge_server.py").read_text(encoding="utf-8")
    assert "client_password_change_request" in bridge
    assert "handle_client_password_change" in bridge
