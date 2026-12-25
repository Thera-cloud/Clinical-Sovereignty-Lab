"""Offline checks for the client weekly brief."""

import os

os.environ.setdefault("JWT_SECRET", "test-only-not-a-real-secret-0123456789abcdef")

from app.routers.nevedal_reports_api import (
    _generate_fallback_brief,
    _metric_notes,
    _plain_text,
    _tool_for_topics,
    _topics_from_texts,
    _trend_from_values,
)


def test_topics_and_tool_follow_this_week():
    topics = _topics_from_texts(["Work has me anxious and I cannot sleep."])
    assert "work" in topics
    assert "anxious" in topics
    name, practice = _tool_for_topics(topics)
    assert name == "5-4-3-2-1 grounding"
    assert "senses" in practice


def test_fallback_brief_is_week_specific_not_generic_template():
    summary = {
        "days_present": 3,
        "conversation_turns": 11,
        "cee_windows": 1,
        "coach_sessions": 0,
        "trend": "dipping",
        "avg_c_emo": 0.41,
        "topics": ["family", "anger"],
    }
    brief = _generate_fallback_brief(
        summary,
        {"family", "anger"},
        ['  Client: I got angry with my sister again.\n  Nate: That landed hard.'],
    )
    assert "192" not in brief
    assert "You showed up for" not in brief
    assert "emotional patterns have been steady" not in brief
    assert "family" in brief
    assert "STOP skill" in brief
    assert "3 days" in brief
    assert "**" not in brief


def test_plain_text_strips_markdown_goal():
    assert _plain_text("**Goal for this week**: rest") == "Goal for this week: rest"


def test_flat_checkin_series_stays_stable():
    assert _trend_from_values([0.25, 0.25, 0.251, 0.25]) == "stable"


def test_metric_notes_explain_days_not_raw_session_rows():
    notes = _metric_notes(3, 11, 0.41, 1, "dipping")
    assert "Days 3" in notes
    assert "11 conversation turns" in notes
    assert "Ask Nate" in notes
