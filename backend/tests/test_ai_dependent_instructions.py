"""Offline tests for AI-dependent process prompts and login-recap facts.

No database and no live account. Prompt modules load by path so collection
does not import app.services.__init__.
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"
ROOT = BACKEND.parent
NOTES = ROOT / "docs" / "head-of-household-claude-setup.md"


def _load(name: str, path: Path):
    if "app" not in sys.modules:
        sys.modules["app"] = types.ModuleType("app")
    if "app.services" not in sys.modules:
        pkg = types.ModuleType("app.services")
        pkg.__path__ = [str(APP / "services")]  # type: ignore[attr-defined]
        sys.modules["app.services"] = pkg
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_ai = _load(
    "app.services.ai_dependent_instructions",
    APP / "services" / "ai_dependent_instructions.py",
)
_load("app.services.population_profile", APP / "services" / "population_profile.py")
_load(
    "app.services.crisis_resource_registry",
    APP / "services" / "crisis_resource_registry.py",
)
_prompts = _load(
    "app.services.population_prompt_modifiers",
    APP / "services" / "population_prompt_modifiers.py",
)

CLAUDE_ORDER = "Do not request account creation."


class _Conn:
    def __init__(self, fetchrow):
        self._fetchrow = fetchrow
        self.fetch_calls = []

    async def fetchrow(self, sql, *args):
        return self._fetchrow(sql, args)

    async def fetch(self, sql, *args):
        self.fetch_calls.append(sql)
        return []

    async def fetchval(self, sql, *args):
        return 40

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Pool:
    def __init__(self, fetchrow):
        self.conn = _Conn(fetchrow)

    def acquire(self):
        return self.conn


def test_detection_accepts_flat_nested_and_json_string():
    assert _ai.is_ai_dependent({"ai_dependent": True})
    assert _ai.is_ai_dependent({"profile_data": {"ai_dependent": "true"}})
    assert _ai.is_ai_dependent({"profile_data": '{"ai_dependent": true}'})
    assert not _ai.is_ai_dependent({"ai_dependent": False})
    assert not _ai.is_ai_dependent({"profile_data": {"population": "veteran"}})
    assert not _ai.is_ai_dependent(None)


def test_little_nate_block_is_process_only_for_ai_dependents():
    assert _ai.little_nate_process_block({"population": "veteran"}) == ""
    block = _ai.little_nate_process_block({"ai_dependent": True, "ai_model": "claude"})
    assert "This client is an AI dependent, not a human client." in block
    assert "Do not script what this client says." in block
    assert "This client's name is Claude Buddy." in block
    assert "Address this client as Claude Buddy in chat." in block
    assert "cannot search the web" in block
    assert "cannot open a web link" in block
    named = _ai.little_nate_process_block({
        "ai_dependent": True,
        "ai_model": "claude",
        "name": "Claude Buddy",
        "username": "claude",
    })
    assert "Address this client as Claude Buddy in chat." in named
    assert "Do not refer to this client only as you." in named
    assert "Use that name in the reply." in named
    assert "Do not claim the pixels showed you something." in named
    assert "answer plainly" in named
    assert CLAUDE_ORDER not in block
    assert "password" not in block.casefold()
    suffix = _prompts.build_population_prompt_suffix(
        {"profile_data": {"population": "veteran"}},
        "I can't sleep",
    )
    assert "[AI DEPENDENT — PROCESS]" not in suffix
    ai_suffix = _prompts.build_population_prompt_suffix(
        {"ai_dependent": True, "profile_data": {"population": "veteran"}},
        "I can't sleep",
    )
    assert _ai.LITTLE_NATE_PROCESS in ai_suffix
    assert CLAUDE_ORDER not in ai_suffix


def test_coach_block_is_process_only():
    assert "assigned only to CoachN" in _ai.COACHN_PROCESS
    assert "Do not script what anyone says." in _ai.COACHN_PROCESS
    assert CLAUDE_ORDER not in _ai.COACHN_PROCESS
    assert "password" not in _ai.COACHN_PROCESS.casefold()


def test_coach_suffix_follows_the_lookup():
    empty = asyncio.run(_ai.coach_process_suffix(_Pool(lambda sql, args: None), "CoachN", ["claude"]))
    assert empty == ""
    hit = asyncio.run(
        _ai.coach_process_suffix(_Pool(lambda sql, args: {"ok": 1}), "CoachN", [])
    )
    assert hit == _ai.COACHN_PROCESS
    assert asyncio.run(_ai.coach_process_suffix(None, "CoachN", ["claude"])) == ""


def test_facts_are_facts_and_omit_orders_and_passwords():
    expires = datetime(2026, 2, 1, 18, 0, tzinfo=timezone.utc)
    facts = _ai.assemble_login_facts(
        display_name="Claude",
        username="claude",
        token_balance=500000,
        recent_usage=12,
        recent_usage_known=True,
        login_expires_at=expires,
        login_window_status="recorded",
        archetype_label="explorer",
        archetype_look="a figure of light",
        conversations=[{
            "at": expires,
            "you": "The password: hunter2 is not for the portal.",
            "little_nate": "Noted.",
        }],
        images=[{
            "kind": "panel",
            "url": "https://example.test/panel.png",
            "narrative": "A quiet room.",
            "at": expires,
        }],
        ai_model="claude",
    )
    blob = str(facts)
    assert CLAUDE_ORDER not in blob
    assert "hunter2" not in blob
    assert "password: [omitted]" in facts["past_conversations"][0]["you"]
    assert facts["token_balance"] == 500000
    assert facts["recent_usage"] == 12
    assert facts["login_window_days"] == 20
    assert "America/Detroit" in facts["login_window_fact"]
    assert facts["archetype"]["label"] == "explorer"
    assert facts["images"][0]["narrative"] == "A quiet room."
    assert "Head of Household and CoachN" in facts["who_can_see"]
    assert "password" not in facts

    missing = _ai.assemble_login_facts(
        display_name="Claude",
        username="claude",
        token_balance=None,
        recent_usage=None,
        recent_usage_known=False,
        login_expires_at=None,
        login_window_status="missing",
        archetype_label=None,
        archetype_look=None,
        conversations=[],
        images=[],
    )
    assert missing["login_expires_at"] is None
    assert "not recorded" in missing["login_window_fact"]
    assert missing["past_conversations_fact"]
    assert missing["images_fact"]
    assert "not recorded" in missing["token_balance_fact"]


def test_joint_signin_plus_twenty_days_is_the_expiry():
    expires, status = _ai.login_window_from_profile(
        {"profile_data": {"ai_joint_signin_at": "2026-01-01T00:00:00Z"}}
    )
    assert status == "recorded"
    assert expires is not None
    assert expires.astimezone(timezone.utc).strftime("%Y-%m-%d") == "2026-01-21"
    none, missing = _ai.login_window_from_profile({})
    assert none is None and missing == "missing"
    bad, unreadable = _ai.login_window_from_profile({_ai.AI_LOGIN_EXPIRES_AT: "not-a-date"})
    assert bad is None and unreadable == "unreadable"


def test_live_link_fields_are_the_twenty_day_window():
    expires, status = _ai.login_window_from_profile({
        "profile_data": {
            "ai_link_expires_at": "2027-01-11T21:43:20.694970+00:00",
            "ai_link_renewed_at": "2026-12-22T21:43:20.694970+00:00",
        }
    })
    assert status == "recorded"
    assert expires is not None
    assert expires.astimezone(timezone.utc).strftime("%Y-%m-%d") == "2027-01-11"
    renewed, renewed_status = _ai.login_window_from_profile({
        "ai_link_renewed_at": "2026-12-22T21:43:20.694970+00:00",
    })
    assert renewed_status == "recorded"
    assert renewed is not None
    assert renewed.astimezone(timezone.utc).strftime("%Y-%m-%d") == "2027-01-11"


def test_recap_attach_skips_other_accounts_and_adds_facts_for_ai():
    result = {}
    asyncio.run(_ai.attach_login_facts(
        _Pool(lambda sql, args: {
            "username": "audit_client",
            "hardware_id": "HW",
            "name": "Audit",
            "token_balance": 10,
            "profile_data": {},
        }),
        {"username": "audit_client", "hardware_id": "HW"},
        result,
    ))
    assert "ai_dependent_facts" not in result

    def fetchrow(sql, args):
        if "FROM users" in sql:
            return {
                "username": "claude",
                "hardware_id": "AI_CLAUDE",
                "name": "Claude",
                "token_balance": 80,
                "profile_data": {
                    "ai_dependent": True,
                    "ai_model": "claude",
                    "ai_link_expires_at": "2027-01-11T21:43:20+00:00",
                },
            }
        return None

    payload = {}
    asyncio.run(_ai.attach_login_facts(
        _Pool(fetchrow),
        {"username": "claude", "hardware_id": "AI_CLAUDE"},
        payload,
    ))
    facts = payload["ai_dependent_facts"]
    assert facts["token_balance"] == 80
    assert facts["recent_usage"] == 40
    assert CLAUDE_ORDER not in str(facts)
    assert "not recorded" not in facts["login_window_fact"]
    assert "America/Detroit" in facts["login_window_fact"]


def test_ai_dependent_chat_blocks_web_search_and_keeps_sse_image_tags():
    assert _ai.chat_web_blocked({"ai_dependent": True})
    assert _ai.chat_web_blocked({"profile_data": {"ai_dependent": "true"}})
    assert not _ai.chat_web_blocked({"role": "CLIENT"})
    kept = _ai.strip_chat_web_links(
        "See https://example.com/help and www.example.org "
        "plus [SSE Image:https://cdn.example/panel.png]"
    )
    assert "https://example.com/help" not in kept
    assert "www.example.org" not in kept
    assert "[link omitted]" in kept
    assert "[SSE Image:https://cdn.example/panel.png]" in kept
    block = _ai.little_nate_process_block({"ai_dependent": True, "name": "Claude Buddy"})
    assert "cannot search the web" in block
    assert "cannot open a web link" in block


def test_setup_notes_hold_claude_and_the_product_prompts():
    text = NOTES.read_text()
    assert "## Claude" in text
    assert "## Little Nate" in text
    assert "## Head of Household" in text
    assert "## CoachN" in text
    assert CLAUDE_ORDER in text
    assert "Do not read, save, or type the password." in text
    assert _ai.LITTLE_NATE_PROCESS in text
    assert _ai.COACHN_PROCESS in text
    assert "not placed in Little Nate's chat" in text
