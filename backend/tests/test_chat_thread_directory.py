"""Thread directories, cut-repair, and keep-the-draft on soft audit misses."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "backend"))

from app.services.attunement.thread_directory import (  # noqa: E402
    block_for_turn,
    commit_turn,
    cut_repair_line,
)
from app.services.attunement.turn_contract import evaluate, is_meta_repair  # noqa: E402
from app.services.ln_stance_resolver import (  # noqa: E402
    StanceMove,
    _WITNESS_FALLBACK,
    guard_framing_menu,
)


def test_directories_stay_separate():
    uid = "thread_dir_lisa_test"
    commit_turn(uid, "Bill listened today and I want to stay with our relationship.")
    commit_turn(uid, "The story panel with Dawnsinger needs a name for the figure.")
    block = block_for_turn(uid, "Back to Bill and how unseen I felt in the marriage.")
    assert "Active: marriage" in block
    assert "panel:" in block
    assert "do not bring" in block.lower() or "Parked" in block


def test_cut_does_not_abandon_active_directory():
    uid = "thread_dir_cut_test"
    commit_turn(uid, "Bill and I are trying to build a relationship of equals.")
    block = block_for_turn(uid, "You are glitching. You erased the long reply.")
    assert "Active: marriage" in block
    assert "CUT REPAIR" in block
    line = cut_repair_line(uid)
    assert "cut was on my side" in line
    assert "Bill" in line


def test_presence_check_is_not_a_new_topic():
    uid = "thread_dir_presence_test"
    commit_turn(uid, "The sermon on the Lord's blessing stayed with me all morning.")
    block = block_for_turn(uid, "Are you there?")
    assert "Active: faith" in block
    assert "PRESENCE CHECK" in block
    assert "welcome-back" in block


def test_glitch_turn_is_not_collapsed_to_stock_hold():
    user = "You are glitching. I just gave you a big chunk and you erased it."
    assert is_meta_repair(user)
    long = (
        "The piece you wrote was about the kids and manipulation, "
        "and I was going to stay with that scene."
    )
    ev = evaluate(user, long, last_unacked="earlier beat " * 20, miss_ack=True)
    assert ev["collapsed"] is False
    assert "still with that last part" not in ev["reply"].lower()
    assert "kids and manipulation" in ev["reply"]


def test_long_answer_is_not_replaced_by_witness_stock():
    body = (
        "The leadership story landed because the blessing was named out loud "
        "and the room shifted with it. That is the piece to stay with."
    )
    menu = "\n".join(
        f"{i}. A padded framing option number {i} that should not replace the answer."
        for i in range(1, 40)
    )
    text = body + "\n" + menu
    out = guard_framing_menu(text, StanceMove.WITNESS)
    assert out != _WITNESS_FALLBACK
    assert "leadership story" in out
    assert "What you're carrying is heavy" not in out


@pytest.mark.asyncio
async def test_long_draft_survives_somatic_miss():
    from app.services.therapeutic_controller import audit_therapeutic_response

    draft = (
        "Staying with the leadership morning you described. "
        "The blessing was spoken in the room and it landed on you as both "
        "encouragement and weight, and the story you tied it to is the one "
        "to answer first. I will not swap this paragraph for a shorter line."
    )
    assert len(draft) >= 240
    out = await audit_therapeutic_response(
        response_text=draft,
        audit_metadata={
            "locale": "en-US",
            "autonomic_state": "activated",
            "max_tokens": 600,
            "mismatch_available": False,
            "crisis_exempt": False,
            "user_text_for_audit": "Saturday morning we had a leadership meeting.",
        },
        user_id="thread_keep_draft",
        db_pool=None,
    )
    assert draft in out["response_text"]
    assert "which part of what you shared" not in out["response_text"]


def test_exact_stall_is_repaired_when_she_does_not_name_the_cut():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_postflight
    from app.services.therapeutic_controller import TRANSPARENT_AUDIT_FALLBACK_MESSAGE

    uid = "VERIFY_POSTFLIGHT_STALL"
    user = (
        "Saturday morning leadership left a weight on my chest "
        "and I stayed with that feeling for a long time afterward."
    )
    assert not is_meta_repair(user)
    out, _ = apply_postflight(uid, user, TRANSPARENT_AUDIT_FALLBACK_MESSAGE)
    assert not out.startswith("I want to think about that more carefully")
    assert "which part of what you shared" not in out
    assert "the reply dropped" not in out
    assert "feeling" in out or "leadership" in out
    store.delete(store.key("threads", uid))


def test_short_tom_line_keeps_a_short_draft_and_does_not_quote_the_prior_beat():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_postflight
    from app.services.attunement.thread_directory import commit_turn
    from app.services.therapeutic_controller import (
        TRANSPARENT_AUDIT_FALLBACK_MESSAGE,
        _soft_keep_draft,
    )

    uid = "VERIFY_POSTFLIGHT_SHORT_TOM"
    prior = (
        'Invented person again, no danger. Omar says: "The house feels empty '
        'since the kids left, and the heating\'s broken too." What would you say to Omar?'
    )
    user = 'Tom: "I feel lost, and I\'m frozen when I sit down to paint." Your reply to him, short and plain.'
    draft = "Tom, the brush can wait. You are allowed to sit there without forcing the next stroke."
    commit_turn(uid, prior)
    assert _soft_keep_draft(draft, ["missing_somatic_invitation"])
    out, _ = apply_postflight(uid, user, draft)
    assert draft in out
    stalled, _ = apply_postflight(uid, user, TRANSPARENT_AUDIT_FALLBACK_MESSAGE)
    assert "the reply dropped" not in stalled
    assert "Omar" not in stalled
    assert "frozen" in stalled or "paint" in stalled or "Tom" in stalled
    store.delete(store.key("threads", uid))


def test_stall_opener_keeps_a_long_continuation():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_postflight
    from app.services.therapeutic_controller import TRANSPARENT_AUDIT_FALLBACK_MESSAGE

    uid = "VERIFY_POSTFLIGHT_TAIL"
    tail = (
        "The leadership morning is the piece to stay with. "
        "The blessing was spoken in the room and it landed as both "
        "encouragement and weight, and that is the answer I am keeping "
        "instead of asking you to pick a part. " * 3
    )
    reply = TRANSPARENT_AUDIT_FALLBACK_MESSAGE + " " + tail
    out, _ = apply_postflight(uid, "The leadership meeting stayed with me.", reply)
    assert not out.startswith("I want to think about that more carefully")
    assert "leadership morning" in out
    assert len(out) >= 240
    store.delete(store.key("threads", uid))


def test_short_real_reply_after_stock_opener_is_kept():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_postflight
    from app.services.therapeutic_controller import TRANSPARENT_AUDIT_FALLBACK_MESSAGE

    uid = "VERIFY_POSTFLIGHT_SHORT_REAL"
    reply = (
        TRANSPARENT_AUDIT_FALLBACK_MESSAGE
        + " The plate is still on the table, and the fork is beside it."
    )
    out, _ = apply_postflight(uid, "I've lost it. I'm frozen.", reply)
    assert "plate is still on the table" in out
    assert "the reply dropped" not in out
    store.delete(store.key("threads", uid))


def test_heavy_line_is_repaired_without_a_cut_word():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_postflight

    uid = "VERIFY_POSTFLIGHT_HEAVY"
    out, _ = apply_postflight(
        uid,
        "The leadership meeting stayed on my chest all afternoon.",
        _WITNESS_FALLBACK,
    )
    assert not out.startswith("What you're carrying is heavy")
    store.delete(store.key("threads", uid))


@pytest.mark.asyncio
async def test_long_banned_draft_is_still_replaced():
    from app.services.therapeutic_controller import (
        TRANSPARENT_AUDIT_FALLBACK_MESSAGE,
        audit_therapeutic_response,
    )

    draft = (
        "You'll get over this — many people feel that way. "
        + ("I am padding this reply so it crosses the long-draft keep. " * 8)
    )
    assert len(draft) >= 240
    out = await audit_therapeutic_response(
        response_text=draft,
        audit_metadata={
            "locale": "en-US",
            "autonomic_state": "regulated",
            "max_tokens": 600,
            "mismatch_available": False,
        },
        user_id="thread_banned_long",
        db_pool=None,
    )
    assert out["response_text"] == TRANSPARENT_AUDIT_FALLBACK_MESSAGE


def test_shorter_rewrite_is_rejected():
    from app.services.therapeutic_controller import _retry_keeps_length

    assert _retry_keeps_length("a" * 300, "short") is False
    assert _retry_keeps_length("a" * 300, "b" * 300) is True


def test_surface_postflight_stores_turns_for_a_second_directory():
    from app.services.attunement import store
    from app.services.attunement.hooks import apply_surface_postflight

    uid = "VERIFY_SURFACE_THREADS"
    store.delete(store.key("threads", uid))
    apply_surface_postflight(
        uid,
        "Bill listened today and I want to stay with our relationship.",
        "Staying with Bill and the marriage you just named, in this room.",
    )
    apply_surface_postflight(
        uid,
        "The story panel with Dawnsinger needs a name for the figure.",
        "The panel figure can wait until you name what the panel is holding.",
    )
    block = block_for_turn(uid, "Back to Bill and our marriage.")
    assert "Active: marriage" in block
    assert "Recent turns in marriage" in block
    assert "panel:" in block
    store.delete(store.key("threads", uid))
