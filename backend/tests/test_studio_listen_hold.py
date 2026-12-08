"""Host/caller listen hold — 1.8s silence, unfinished thought extends."""

from app.services.studio_listen_hold import LISTEN_HOLD_MS, LISTEN_SILENCE_MS, hold_floor_ms


def test_finished_thought_is_base_silence():
    from app.services.studio_voice_floor import SMART_TURN_MS

    assert hold_floor_ms("I want to talk about my week.") == SMART_TURN_MS
    assert hold_floor_ms("How are you feeling Nate") == LISTEN_SILENCE_MS


def test_named_hold_phrases_extend():
    assert hold_floor_ms("I want to talk a moment to think deeper") == LISTEN_HOLD_MS
    assert hold_floor_ms("let me say more about this") == LISTEN_HOLD_MS
    assert hold_floor_ms("let me pause for a second to think about this") == LISTEN_HOLD_MS


def test_unfinished_last_word_extends():
    assert hold_floor_ms("what I need is") == LISTEN_HOLD_MS
    assert hold_floor_ms("I was going to say um") == LISTEN_HOLD_MS
    assert hold_floor_ms("and then") == LISTEN_HOLD_MS


def test_short_stem_extends():
    assert hold_floor_ms("hold on") == LISTEN_HOLD_MS
    assert hold_floor_ms("give me a second") == LISTEN_HOLD_MS
    assert hold_floor_ms("wait") == LISTEN_HOLD_MS


def test_ellipsis_and_empty():
    assert hold_floor_ms("I was going to say...") == LISTEN_HOLD_MS
    assert hold_floor_ms("") == LISTEN_SILENCE_MS


def test_prime_match_allows_small_growth():
    from app.services.studio_listen_hold import prime_clear, prime_match, prime_store, prime_take

    assert prime_match("I want to talk about my week", "I want to talk about my week and")
    assert not prime_match("hello there friends", "something completely different")
    prime_clear("sid-prime")
    prime_store("sid-prime", "I want to talk about my week", "Yeah, that week sounds heavy.")
    assert prime_take("sid-prime", "I want to talk about my week") == "Yeah, that week sounds heavy."
    assert prime_take("sid-prime", "I want to talk about my week") is None


def test_prime_turn_skips_thread_until_commit():
    import asyncio

    from app.services.studio_listen_hold import prime_clear
    from app.services.studio_session_service import cohost_turn, thread_text

    sid = "sid-prime-hold"
    prime_clear(sid)
    primed = asyncio.run(
        cohost_turn(
            None,
            sid,
            "Nate, I want to talk about my week and how heavy it felt",
            event="prime",
        )
    )
    assert primed["ok"] is True
    assert primed.get("primed") is True
    assert primed["text"]
    assert thread_text(sid) == ""
    committed = asyncio.run(
        cohost_turn(
            None,
            sid,
            "Nate, I want to talk about my week and how heavy it felt",
            event="commit",
        )
    )
    assert committed["text"] == primed["text"]
    assert committed.get("provider") == "prime"
    assert "NATE:" not in thread_text(sid)
    from app.services.studio_session_service import confirm_nate_spoken

    asyncio.run(confirm_nate_spoken(None, sid, committed["text"]))
    assert "NATE:" in thread_text(sid)


def test_mid_thought_caption_stays_quiet():
    import asyncio

    from app.services.studio_session_service import cohost_turn

    out = asyncio.run(
        cohost_turn(
            None,
            "sid-quiet-cap",
            "HOST: and then I was thinking",
            event="caption",
        )
    )
    assert out["ok"] is True
    assert out.get("quiet") is True
    assert (out.get("text") or "") == ""


def test_room_html_mirrors_hold():
    from pathlib import Path

    html = (Path(__file__).resolve().parents[2] / "mobile/web/studio_nate_room.html").read_text()
    assert "var LISTEN_SILENCE_MS = 1800;" in html
    assert "var LISTEN_HOLD_MS = 7000;" in html
    assert "var SMART_TURN_MS = 700;" in html
    assert "return SMART_TURN_MS;" in html
    assert "var CAP_REC_TAIL_MS = 1100;" in html
    assert "var THINK_HOLD_MS = 12000;" in html
    assert "var BARGE_MS = 5500;" in html
    assert "function holdFloorMs" in html
    assert "function primeHold" in html
    assert "function deliverHold" in html
    assert "function playPrimedHold" in html
    assert "function armThinkHold" in html
    assert "nateThinker" in html
    assert "identity === activeId" in html
    assert "holdTextMatches" in html
    assert "rec.continuous = true;" in html
    assert "function releaseCapSoon" in html
