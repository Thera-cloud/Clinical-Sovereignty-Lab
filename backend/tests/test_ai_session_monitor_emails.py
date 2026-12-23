"""Offline tests for AI-dependent session monitor emails."""

from __future__ import annotations

import hashlib
import inspect
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

os.environ.setdefault("JWT_SECRET", "test-secret-" + uuid.uuid4().hex)
os.environ.setdefault("PUBLIC_API_BASE", "https://api.example.test")
os.environ.setdefault("ENABLE_AI_SESSION_MONITOR", "true")
os.environ.setdefault("DATABASE_URL", "")
os.environ.setdefault("REDIS_URL", "")
os.environ.setdefault("AZURE_API_KEY", "ci")
os.environ.setdefault("AZURE_OPENAI_ENDPOINT", "https://example.invalid")
os.environ.setdefault("POSTGRES_PASSWORD", "ci")
os.environ.setdefault("ADMIN_USERNAME", "ci")
os.environ.setdefault("ADMIN_PASSWORD", "ci")

from app.services import ai_session_monitor as mon
from app.services.ai_session_monitor import (
    AiSessionMonitor,
    access_is_lapsing,
    build_monitor_email,
    plan_session_transition,
    verify_monitor_token,
    verify_stored_password,
)
from app.routers.ai_session_monitor_api import router
from app.services.api_server import get_current_user

CLINICAL = "panic attack and a trauma diagnosis"
NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)


def _hash(password: str) -> str:
    salt = "ab" * 16
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100000).hex()
    return f"{salt}:{digest}"


class MemoryStore:
    def __init__(self):
        self.dependents = []
        self.turns = []
        self.cursors = {}
        self.sessions = []
        self.notices = []
        self.passwords = {}
        self.coach = {"username": "CoachN", "email": "coachn@example.test"}

    async def list_dependents(self):
        return [dict(dep) for dep in self.dependents]

    async def find_dependent(self, username_or_hw):
        for dep in self.dependents:
            if username_or_hw in (dep["username"], dep["hardware_id"]):
                return dict(dep)
        return None

    async def coach_contact(self):
        return dict(self.coach)

    async def password_hash(self, username):
        return self.passwords.get(username, "")

    async def ensure_cursor(self, username, id_keys):
        if username in self.cursors:
            return False, self.cursors[username]
        ids = [t["id"] for t in self.turns if t["user_id"] in id_keys]
        high = max(ids) if ids else 0
        self.cursors[username] = high
        return True, high

    async def set_cursor(self, username, history_id):
        self.cursors[username] = int(history_id)

    def _matched(self, id_keys):
        return [t for t in self.turns if t["user_id"] in id_keys]

    async def turns_after(self, id_keys, after_id):
        return [dict(t) for t in self._matched(id_keys) if t["id"] > after_id]

    async def turns_up_to(self, id_keys, up_to_id, limit=8):
        rows = [t for t in self._matched(id_keys) if t["id"] <= up_to_id]
        rows = sorted(rows, key=lambda t: t["id"])[-limit:]
        return [dict(t) for t in rows]

    async def turns_between(self, id_keys, after_id, up_to_id):
        rows = [t for t in self._matched(id_keys) if after_id < t["id"] <= up_to_id]
        return [dict(t) for t in sorted(rows, key=lambda t: t["id"])]

    async def get_session(self, session_id):
        for session in self.sessions:
            if session["id"] == session_id:
                return dict(session)
        return None

    async def open_session(self, username):
        for session in self.sessions:
            if session["dependent_username"] == username and session.get("ended_at") is None:
                return dict(session)
        return None

    async def insert_session(self, row):
        self.sessions.append(dict(row))

    async def delete_session(self, session_id):
        self.sessions = [s for s in self.sessions if s["id"] != session_id]

    async def touch_session(self, session_id, last_activity, high_water):
        for session in self.sessions:
            if session["id"] == session_id and session.get("ended_at") is None:
                session["last_activity_at"] = last_activity
                session["history_high_water"] = max(session["history_high_water"], int(high_water))

    async def close_session(self, session_id, ended_at, reason, tokens_left):
        for session in self.sessions:
            if session["id"] == session_id and session.get("ended_at") is None:
                session["ended_at"] = ended_at
                session["end_reason"] = reason
                session["tokens_left_at_end"] = tokens_left

    async def insert_notice(self, row):
        self.notices.append(dict(row))

    async def delete_notice(self, notice_id):
        self.notices = [n for n in self.notices if n["id"] != notice_id]

    async def get_notice(self, notice_id):
        for notice in self.notices:
            if notice["id"] == notice_id:
                return dict(notice)
        return None

    async def last_notice_at(self, username, notice_type):
        times = [
            n["created_at"]
            for n in self.notices
            if n["dependent_username"] == username and n["notice_type"] == notice_type
        ]
        return max(times) if times else None


class Box:
    def __init__(self, ok=True):
        self.ok = ok
        self.sent = []

    async def send(self, to_email, subject, body):
        self.sent.append({"to": to_email, "subject": subject, "body": body})
        return self.ok


def _dep():
    return {
        "username": "claude",
        "hardware_id": "CHILD_CLAUDE_ID",
        "tokens_left": 480000,
        "hoh_username": "household",
        "hoh_email": "hoh@example.test",
        "access_expires_at": NOW + timedelta(days=10),
    }


def _monitor(store, box, when=None):
    clock = {"now": when or NOW}

    def now_fn():
        return clock["now"]

    monitor = AiSessionMonitor(store, box, quiet_seconds_value=20 * 60, now_fn=now_fn)
    monitor.clock = clock
    return monitor


def _turn(turn_id, text, when):
    return {
        "id": turn_id,
        "user_id": "CHILD_CLAUDE_ID",
        "user_text": text,
        "ai_text": "I am here.",
        "created_at": when,
    }


def _bodies(box):
    return [item["body"] for item in box.sent]


def test_email_is_only_event_tokens_and_link():
    assert list(inspect.signature(build_monitor_email).parameters) == ["event", "tokens_left", "link"]
    subject, body = build_monitor_email(
        "session_started",
        480000,
        "https://api.example.test/api/ai-session-monitor/coach?token=abc",
    )
    assert subject == "Session started"
    assert body == (
        "Session started\n"
        "Tokens left: 480000\n"
        "https://api.example.test/api/ai-session-monitor/coach?token=abc\n"
    )
    assert CLINICAL not in body
    assert "summary" not in body.lower()
    assert "key point" not in body.lower()


def test_hmac_roundtrip_tamper_and_expiry(monkeypatch):
    token = mon.make_monitor_token("notice-1", "coach")
    assert verify_monitor_token(token) == ("notice-1", "coach")
    flipped = token[:-1] + ("0" if token[-1] != "0" else "1")
    assert verify_monitor_token(flipped) is None
    start = 1_700_000_000
    monkeypatch.setattr(mon.time, "time", lambda: start)
    fresh = mon.make_monitor_token("notice-2", "hoh")
    monkeypatch.setattr(mon.time, "time", lambda: start + mon.TOKEN_TTL_SECONDS + 5)
    assert verify_monitor_token(fresh) is None


def test_password_hash_colon_format():
    stored = _hash("correct-horse")
    assert verify_stored_password("correct-horse", stored) is True
    assert verify_stored_password("wrong", stored) is False
    assert verify_stored_password("correct-horse", "plaintext") is False


def test_transition_and_lapse_rules():
    open_session = {"last_activity_at": NOW}
    assert plan_session_transition(
        now=NOW, open_session=None, new_activity_at=NOW, quiet_seconds_value=1200
    ) == "start"
    assert plan_session_transition(
        now=NOW, open_session=open_session, new_activity_at=NOW, quiet_seconds_value=1200
    ) == "touch"
    assert plan_session_transition(
        now=NOW + timedelta(minutes=19),
        open_session=open_session,
        new_activity_at=None,
        quiet_seconds_value=1200,
    ) == "none"
    assert plan_session_transition(
        now=NOW + timedelta(minutes=20),
        open_session=open_session,
        new_activity_at=None,
        quiet_seconds_value=1200,
    ) == "end"
    assert access_is_lapsing(
        tokens_left=1000, expires_at=NOW + timedelta(days=10), now=NOW, token_warn=50000, warn_hours=48
    ) is True
    assert access_is_lapsing(
        tokens_left=400000, expires_at=NOW + timedelta(hours=24), now=NOW, token_warn=50000, warn_hours=48
    ) is True
    assert access_is_lapsing(
        tokens_left=400000, expires_at=NOW + timedelta(days=10), now=NOW, token_warn=50000, warn_hours=48
    ) is False


@pytest.mark.asyncio
async def test_start_end_quiet_and_expiration_emails_omit_the_talk():
    store = MemoryStore()
    store.dependents.append(_dep())
    store.turns.append(_turn(1, "older " + CLINICAL, NOW - timedelta(days=1)))
    box = Box()
    monitor = _monitor(store, box)
    assert await monitor.cycle() == []
    assert box.sent == []

    store.turns.append(_turn(2, CLINICAL, NOW))
    sent = await monitor.cycle()
    assert sent[0]["event"] == "session_started"
    assert len(box.sent) == 2
    audiences = sorted(item["to"] for item in box.sent)
    assert audiences == ["coachn@example.test", "hoh@example.test"]
    for body in _bodies(box):
        assert CLINICAL not in body
        assert "I am here." not in body
        assert body.startswith("Session started\nTokens left: 480000\n")
        assert "summary" not in body.lower()
    assert any("https://coach.sovereignsanctuary.net/?ai_notice=" in body for body in _bodies(box))
    assert any("/api/ai-session-monitor/household?token=" in body for body in _bodies(box))
    assert all("/api/ai-session-monitor/coach?" not in body for body in _bodies(box))
    notice = store.notices[-1]
    assert CLINICAL in notice["summary"]

    box.sent.clear()
    monitor.clock["now"] = NOW + timedelta(minutes=19)
    assert await monitor.cycle() == []
    monitor.clock["now"] = NOW + timedelta(minutes=20)
    ended = await monitor.cycle()
    assert ended[0]["event"] == "session_ended"
    assert store.sessions[0]["end_reason"] == "quiet"
    for body in _bodies(box):
        assert body.startswith("Session ended\nTokens left: 480000\n")
        assert CLINICAL not in body

    box.sent.clear()
    store.dependents[0]["tokens_left"] = 1000
    monitor.clock["now"] = NOW + timedelta(minutes=21)
    lapsed = await monitor.cycle()
    assert lapsed[0]["event"] == "tokens_and_time_lapsing"
    for body in _bodies(box):
        assert body.startswith("Tokens and time are lapsing\nTokens left: 1000\n")
        assert CLINICAL not in body
    again = len(box.sent)
    monitor.clock["now"] = NOW + timedelta(minutes=22)
    assert await monitor.cycle() == []
    assert len(box.sent) == again


@pytest.mark.asyncio
async def test_explicit_end_and_failed_send_retries():
    store = MemoryStore()
    store.dependents.append(_dep())
    store.cursors["claude"] = 0
    store.turns.append(_turn(1, CLINICAL, NOW))
    box = Box()
    monitor = _monitor(store, box)
    await monitor.cycle()
    assert store.sessions[0].get("ended_at") is None
    result = await monitor.end_chat("claude")
    assert result["ended"] is True
    assert store.sessions[0]["end_reason"] == "explicit"
    assert await monitor.end_chat("CHILD_CLAUDE_ID") == {"status": "ok", "ended": False}
    assert await monitor.end_chat("someone-else") == {"status": "ok", "ended": False}

    store2 = MemoryStore()
    store2.dependents.append(_dep())
    store2.cursors["claude"] = 0
    store2.turns.append(_turn(1, CLINICAL, NOW))
    dead = Box(ok=False)
    monitor2 = _monitor(store2, dead)
    await monitor2.cycle()
    assert store2.sessions == []
    assert store2.notices == []
    assert store2.cursors["claude"] == 0
    dead.ok = True
    retried = await monitor2.cycle()
    assert retried[0]["kept"] is True


def _client(store, box):
    app = FastAPI()
    app.state.ai_session_monitor = _monitor(store, box)
    app.include_router(router)
    return TestClient(app), app


def test_routes_require_sign_in_before_summary():
    store = MemoryStore()
    store.passwords["CoachN"] = _hash("coach-secret")
    store.passwords["household"] = _hash("hoh-secret")
    notice_id = "notice-9"
    store.dependents.append(_dep())
    store.sessions.append({
        "id": "sess",
        "dependent_username": "claude",
        "hoh_username": "household",
        "started_at": NOW,
        "last_activity_at": NOW,
        "history_at_start": 0,
        "history_high_water": 1,
        "ended_at": NOW,
    })
    store.turns.append(_turn(1, CLINICAL, NOW))
    store.notices.append({
        "id": notice_id,
        "dependent_username": "claude",
        "hoh_username": "household",
        "notice_type": "session_ended",
        "session_id": "sess",
        "tokens_left": 480000,
        "summary": "This talk\nClaude: " + CLINICAL,
        "key_points": [CLINICAL],
        "created_at": NOW,
    })
    client, _app = _client(store, Box())
    coach_token = mon.make_monitor_token(notice_id, "coach")
    hoh_token = mon.make_monitor_token(notice_id, "hoh")

    coach_url = f"/api/ai-session-monitor/coach?token={coach_token}"
    hoh_url = f"/api/ai-session-monitor/household?token={hoh_token}"
    blocked = client.get(coach_url, follow_redirects=False)
    assert blocked.status_code == 302
    assert CLINICAL not in blocked.text
    assert "coach.sovereignsanctuary.net" in blocked.headers["location"]
    assert "ai_notice=" in blocked.headers["location"]
    assert "Sign in as the CoachN" not in blocked.text
    assert client.get(f"/api/ai-session-monitor/household?token={coach_token}").status_code == 404
    assert client.get(f"/api/ai-session-monitor/coach?token={hoh_token}").status_code == 404

    unsigned = client.get(f"/api/ai-session-monitor/coach/notice?token={coach_token}")
    assert unsigned.status_code == 401
    assert CLINICAL not in unsigned.text

    app = client.app
    app.dependency_overrides[get_current_user] = lambda: {
        "username": "CoachN",
        "role": "COACH",
    }
    opened = client.get(f"/api/ai-session-monitor/coach/notice?token={coach_token}")
    assert opened.status_code == 200
    payload = opened.json()
    assert payload["event"] == "Session ended"
    assert payload["tokens_left"] == 480000
    assert CLINICAL in payload["summary"]
    assert payload["conversations"]
    assert payload["conversations"][0]["user"] == CLINICAL
    assert payload["conversations"][0]["ai"] == "I am here."
    app.dependency_overrides.clear()

    household = client.post(hoh_url, data={"token": hoh_token, "username": "household", "password": "hoh-secret"})
    assert household.status_code == 200
    assert CLINICAL in household.text
    coach_on_household = client.post(
        hoh_url, data={"token": hoh_token, "username": "CoachN", "password": "coach-secret"}
    )
    assert coach_on_household.status_code == 401
    assert CLINICAL not in coach_on_household.text


def test_end_route_uses_the_signed_in_dependent():
    store = MemoryStore()
    store.dependents.append(_dep())
    store.cursors["claude"] = 1
    store.sessions.append({
        "id": "open-1",
        "dependent_username": "claude",
        "hoh_username": "household",
        "started_at": NOW,
        "last_activity_at": NOW,
        "history_at_start": 0,
        "history_high_water": 1,
        "ended_at": None,
    })
    store.turns.append(_turn(1, CLINICAL, NOW))
    client, app = _client(store, Box())

    app.dependency_overrides[get_current_user] = lambda: {
        "username": "claude",
        "hardware_id": "CHILD_CLAUDE_ID",
        "role": "CLIENT",
    }
    response = client.post("/api/ai-session-monitor/end", json={"username": "someone-else"})
    assert response.status_code == 200
    assert response.json()["ended"] is True
    assert CLINICAL not in response.text
    assert store.sessions[0]["end_reason"] == "explicit"
