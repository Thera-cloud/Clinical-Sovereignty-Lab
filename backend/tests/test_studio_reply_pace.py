"""First sentence leaves before the reply finishes, and Nate is stored only when played."""

import asyncio
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def test_first_sentence_streams_and_nate_waits_for_confirm():
    from app.services.studio_session_service import (
        cohost_turn,
        confirm_nate_spoken,
        thread_text,
    )

    async def run():
        gate = asyncio.Event()

        async def fake_stream(*_a, **_k):
            yield "First sentence here. ", "workers_ai"
            yield "The rest is still ", "workers_ai"
            await gate.wait()
            yield "being written.", "workers_ai"

        sid = "sid-pace"
        q = asyncio.Queue()
        with patch(
            "app.services.sovereign_chat_client.generate_streaming",
            fake_stream,
        ):
            task = asyncio.create_task(
                cohost_turn(None, sid, "Tell me about the week.", sentence_queue=q)
            )
            first = await asyncio.wait_for(q.get(), 2)
            assert first["sentence"].startswith("First sentence")
            assert not task.done()
            assert "NATE:" not in thread_text(sid)
            gate.set()
            out = await asyncio.wait_for(task, 2)
        assert "being written" in out["text"]
        assert "NATE:" not in thread_text(sid)
        assert "Tell me about the week" in thread_text(sid)
        stored = await confirm_nate_spoken(None, sid, first["sentence"])
        assert stored["ok"] is True
        assert "NATE:" in thread_text(sid)
        blocked = await confirm_nate_spoken(None, sid, "I diagnose you now.")
        assert blocked["ok"] is False

    asyncio.run(run())


def test_blocked_first_sentence_is_not_voiced():
    from app.services.studio_session_service import cohost_turn, guard_spoken_sentence

    async def fake_stream(*_a, **_k):
        yield "I diagnose you now. A later line.", "workers_ai"

    async def run():
        with patch(
            "app.services.sovereign_chat_client.generate_streaming",
            fake_stream,
        ):
            out = await cohost_turn(None, "sid-block", "What is wrong with me?")
        assert "diagnose" not in (out.get("text") or "").lower()
        assert out["text"]

    assert guard_spoken_sentence("I diagnose you now.", "sid-block", False) == ""
    asyncio.run(run())


def test_later_blocked_sentence_is_dropped():
    from app.services.studio_session_service import cohost_turn

    async def fake_stream(*_a, **_k):
        yield "A fine opening. I diagnose you now.", "workers_ai"

    async def run():
        with patch(
            "app.services.sovereign_chat_client.generate_streaming",
            fake_stream,
        ):
            out = await cohost_turn(None, "sid-later", "Keep going.")
        assert out["text"].startswith("A fine opening")
        assert "diagnose" not in out["text"].lower()

    asyncio.run(run())


def test_rex_close_is_detached_and_floor_has_no_tools():
    phone = (ROOT / "backend/app/services/studio_phone_voice.py").read_text()
    rex = phone.split("async def synthesize_rex_wav", 1)[1].split(
        "async def synthesize_onyx_wav", 1
    )[0]
    assert "detach_close(ws)" in rex
    assert "await ws.close" not in rex
    assert "studio voice path=" in phone
    floor = (ROOT / "backend/app/services/studio_voice_floor.py").read_text()
    assert "call a tool first" not in floor
    assert "pending" in floor
