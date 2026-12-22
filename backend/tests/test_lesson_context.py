"""Conversation lessons keep surrounding turns. Offline, no live data."""
import inspect
from pathlib import Path

import pytest

from app.services.lesson_approval import MAX_LESSON_CHARS, MIN_LESSON_CHARS, redact_draft
from app.services.lesson_context import (
    assemble_contextual_lesson,
    approved_lesson_share_text,
    build_conversation_lesson,
    load_prior_turns,
)
from app.websocket.crystal_recall_bridge import _GLOBAL_SNIPPET, _USER_SNIPPET


PRIOR = [
    {
        "user_text": "I shut down whenever the house gets loud after dinner.",
        "ai_text": "What happens in you when the noise starts?",
    },
    {
        "user_text": "I leave the room and tell myself I am fine.",
        "ai_text": "Leaving sounds like a way to stay safe.",
    },
]
CURRENT_USER = (
    "Tonight I stayed and said I was scared, because last time I left "
    "and then could not sleep. I needed someone to know why I go quiet."
)
CURRENT_NATE = (
    "You stayed because leaving last time left you alone with the fear. "
    "The quiet was protection, and tonight you named it."
)


def test_lesson_keeps_surrounding_turns_and_why():
    text = assemble_contextual_lesson(PRIOR, CURRENT_USER, CURRENT_NATE)
    assert "I shut down whenever the house gets loud after dinner." in text
    assert "What happens in you when the noise starts?" in text
    assert CURRENT_USER in text
    assert CURRENT_NATE in text
    assert "because of the turns above" in text
    assert len(text) > 300


def test_long_current_turn_is_not_cut_at_300_or_200():
    user = "I feel ashamed. " + ("The fear stayed in my chest after I spoke. " * 12)
    nate = "That shame showed up after you stayed. " + ("You named the fear instead of leaving. " * 8)
    assert len(user) > 300
    assert len(nate) > 200
    text = assemble_contextual_lesson([], user, nate)
    assert user.strip() in text
    assert nate.strip() in text


def test_over_cap_drops_oldest_prior_turn_not_the_current_words():
    prior = [
        {"user_text": "Oldest turn about the kitchen light.", "ai_text": "What did the light mean?"},
        {"user_text": "Middle turn about staying in the room.", "ai_text": "Staying mattered."},
        {"user_text": "Newest prior turn about naming fear.", "ai_text": "You named it."},
    ]
    current = "I stayed because leaving last night made the fear worse."
    text = assemble_contextual_lesson(prior, current, "You stayed and named the fear.", max_chars=280)
    assert current in text
    assert "Oldest turn about the kitchen light." not in text
    assert len(text) <= 280


def test_approved_share_text_keeps_more_than_200_characters():
    lesson = assemble_contextual_lesson(PRIOR, CURRENT_USER, CURRENT_NATE)
    assert len(lesson) > 200
    shared = approved_lesson_share_text(lesson)
    assert shared == lesson[:MAX_LESSON_CHARS]
    assert len(shared) > 200
    assert CURRENT_USER in shared


def test_recall_and_lesson_caps_hold_approved_context():
    assert MAX_LESSON_CHARS >= 6000
    assert MIN_LESSON_CHARS == 40
    assert _GLOBAL_SNIPPET >= MAX_LESSON_CHARS
    assert _USER_SNIPPET >= 300


def test_cleaner_removes_name_and_contact_from_lesson():
    raw = assemble_contextual_lesson(
        PRIOR,
        "Marisol Vance said call 555-010-2299 or write marisol@example.com about the fear.",
        "You named the fear after staying.",
    )
    cleaned = redact_draft(
        raw,
        {"name": "Marisol Vance", "username": "marisolv", "hardware_id": "CLIENT_M_ID"},
        ["Marisol Vance"],
    )
    assert "Marisol" not in cleaned
    assert "Vance" not in cleaned
    assert "555-010-2299" not in cleaned
    assert "marisol@example.com" not in cleaned
    assert "fear" in cleaned


@pytest.mark.asyncio
async def test_build_lesson_uses_history_and_does_not_call_a_model():
    class Conn:
        async def fetchrow(self, sql, *args):
            if "FROM users" in sql:
                return {"username": "tester", "hardware_id": "CLIENT_T_ID", "name": "Pat Lee"}
            return None

        async def fetch(self, sql, *args):
            if "conversation_history" in sql:
                return list(reversed(PRIOR))
            return []

    class Pool:
        def acquire(self):
            conn = Conn()

            class Ctx:
                async def __aenter__(self_inner):
                    return conn

                async def __aexit__(self_inner, *exc):
                    return False

            return Ctx()

    turns = await load_prior_turns(Pool(), "CLIENT_T_ID", CURRENT_USER)
    assert turns[0]["user_text"].startswith("I shut down")
    lesson = await build_conversation_lesson(
        Pool(), "CLIENT_T_ID", CURRENT_USER, CURRENT_NATE, prior_turns=PRIOR, names=["Pat Lee"],
    )
    assert "I shut down whenever the house gets loud after dinner." in lesson
    assert CURRENT_USER in lesson
    assert "Pat Lee" not in lesson
    src = inspect.getsource(build_conversation_lesson)
    assert "generate(" not in src
    assert "router" not in src


def test_crystallize_queues_contextual_lesson_not_the_fragment():
    src = Path(__file__).resolve().parents[1] / "app" / "websocket" / "crystal_recall_bridge.py"
    text = src.read_text()
    start = text.index("async def crystallize_from_conversation(")
    body = text[start:start + 9000]
    assert "user_text[:300]" not in body
    assert "nate_response[:200]" not in body
    assert "build_conversation_lesson" in body
    assert "lesson_text" in body


def test_synthesis_no_longer_cuts_approved_lessons_at_200():
    src = Path(__file__).resolve().parents[1] / "app" / "websocket" / "bridge_server.py"
    text = src.read_text()
    start = text.index("async def _synthesize_learnings(")
    body = text[start:start + 2500]
    assert '(l.get("content") or "")[:200]' not in body
    assert '(l.get("content") or "")[:6000]' in body
