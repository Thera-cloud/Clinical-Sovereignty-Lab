"""Studio sessions — show_mode forced true. QUANTUM-CRYSTAL-ARCH"""

from __future__ import annotations

import array
import asyncio
import logging
import math
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict

from app.services.studio_invariants import LN_COHOST_LABEL, guest_video_allowed

def _show_pace_logs(log: logging.Logger) -> logging.Logger:
    """The process log keeps warnings. These timing lines must still be visible."""
    log.setLevel(logging.INFO)
    if not getattr(log, "_pace_visible", False):
        handler = logging.StreamHandler()
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
        log._pace_visible = True
    return log


logger = _show_pace_logs(logging.getLogger("studio_session"))

_THREAD: Dict[str, list] = {}
_THREAD_MAX = 40
# 3-minute spoken reply (~450 words) stays intact in the transcript.
_LINE_STORE = 3600


def live_reply_max_tokens(blob: str, howto: bool) -> int:
    """Live takes stay short. Howto can run longer. QUANTUM-CRYSTAL-ARCH"""
    words = len((blob or "").split())
    if howto:
        return 280
    if words <= 6:
        return 72
    if words >= 40:
        return 160
    return 140


_BLOCKED_LINE = "I'll keep this on the educational side and stay with the room."
_SENT_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


def take_ready_sentences(buf: str, final: bool = False):
    """Split on a finished sentence. Keep the tail until the stream ends."""
    text = buf or ""
    if not text.strip():
        return [], ""
    parts = _SENT_BOUNDARY.split(text)
    if final:
        return [p.strip() for p in parts if p.strip()], ""
    if len(parts) < 2:
        return [], text
    ready = [p.strip() for p in parts[:-1] if p.strip()]
    return ready, parts[-1]


def guard_spoken_sentence(text: str, session_id: str, is_last: bool) -> str:
    """Run the on-air guard on one sentence before it can be voiced."""
    from app.services.studio_invariants import inv6_blocks
    from app.services.studio_product_brief import (
        drop_trailing_question,
        ends_with_question,
        sanitize_onair,
    )
    from app.services.studio_public_depth import guard_onair
    from app.services.studio_show_thread import read_show

    raw = (text or "").strip()
    if not raw or inv6_blocks(raw):
        return ""
    played = thread_text(session_id)
    for cite in read_show(session_id).get("citations") or []:
        played += " " + str(cite.get("title") or "")
    cleaned = guard_onair(sanitize_onair(raw), source=played)
    spoken = (cleaned or sanitize_onair(raw) or "").strip()
    if (
        is_last
        and spoken
        and ends_with_question(spoken)
        and ends_with_question(_last_nate_line(session_id))
    ):
        trimmed = drop_trailing_question(spoken)
        if trimmed:
            spoken = trimmed
    return spoken.strip()


async def _push_turn(queue, payload: Dict[str, Any]) -> None:
    if queue is not None and payload is not None:
        await queue.put(payload)


async def confirm_nate_spoken(db_pool, session_id: str, text: str) -> Dict[str, Any]:
    """Store Nate's line only after the room has started playing it."""
    spoken = guard_spoken_sentence(text, session_id, is_last=False)
    if not spoken:
        return {"ok": False, "reason": "blocked", "code": 422}
    remember_line(session_id, "NATE", spoken)
    await _persist_line(db_pool, session_id, "cohost_ai", "NATE", spoken)
    return {"ok": True, "text": spoken}


async def create_session(db_pool, show_id: str, coach_id: str) -> Dict[str, Any]:
    if not db_pool:
        return {"ok": False, "reason": "no_db", "code": 503}
    admitted = await _preflight()
    if not admitted.get("ok"):
        return admitted
    async with db_pool.acquire() as conn:
        show = await conn.fetchrow(
            "SELECT id FROM studio_shows WHERE id = $1::uuid AND coach_id = $2",
            show_id,
            coach_id,
        )
        if not show:
            return {"ok": False, "reason": "not_found", "code": 404}
        sess = await conn.fetchrow(
            """
            INSERT INTO studio_sessions (show_id, show_mode, state, started_at)
            VALUES ($1::uuid, TRUE, 'active', NOW())
            RETURNING id, show_id, show_mode, state, started_at
            """,
            show_id,
        )
        host = await conn.fetchrow(
            """
            INSERT INTO session_legs (session_id, role, label, state)
            VALUES ($1::uuid, 'host', $2, 'live')
            RETURNING id, role, video_track_key
            """,
            sess["id"],
            "Host",
        )
        nate = await conn.fetchrow(
            """
            INSERT INTO session_legs (session_id, role, label, state)
            VALUES ($1::uuid, 'cohost_ai', $2, 'live')
            RETURNING id, role, video_track_key
            """,
            sess["id"],
            LN_COHOST_LABEL,
        )
    token = secrets.token_urlsafe(24)
    return {
        "ok": True,
        "session": {
            "id": str(sess["id"]),
            "show_id": str(sess["show_id"]),
            "show_mode": True,
            "state": sess["state"],
            "join_token": token,
            "legs": [
                {"id": str(host["id"]), "role": "host"},
                {"id": str(nate["id"]), "role": "cohost_ai", "label": LN_COHOST_LABEL},
            ],
        },
        "preflight": admitted,
    }


async def end_session(db_pool, session_id: str, coach_id: str) -> Dict[str, Any]:
    if not db_pool:
        return {"ok": False, "reason": "no_db", "code": 503}
    egress_id = ""
    try:
        async with db_pool.acquire() as conn:
            prior = await conn.fetchrow(
                """
                SELECT s.egress_id
                FROM studio_sessions s
                JOIN studio_shows sh ON sh.id = s.show_id
                WHERE s.id = $1::uuid AND sh.coach_id = $2
                """,
                session_id,
                coach_id,
            )
        if prior:
            egress_id = (prior.get("egress_id") or "").strip()
    except Exception as exc:
        logger.warning("studio end egress lookup: %s", exc)
    try:
        from app.services.studio_livekit import stop_session_egress

        await stop_session_egress(session_id, egress_id)
    except Exception as exc:
        logger.warning("studio stop egress: %s", exc)
    try:
        from app.services.studio_media_tape import finish_show_tape

        await finish_show_tape(db_pool, session_id)
    except Exception as exc:
        logger.warning("studio finish show tape: %s", exc)
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE studio_sessions s
            SET state = 'ended', ended_at = NOW()
            FROM studio_shows sh
            WHERE s.id = $1::uuid AND s.show_id = sh.id AND sh.coach_id = $2
              AND s.state <> 'ended'
            RETURNING s.id, s.state, s.show_id, s.started_at, s.ended_at
            """,
            session_id,
            coach_id,
        )
    if not row:
        async with db_pool.acquire() as conn:
            ended = await conn.fetchrow(
                """
                SELECT s.id FROM studio_sessions s
                JOIN studio_shows sh ON sh.id = s.show_id
                WHERE s.id = $1::uuid AND sh.coach_id = $2 AND s.state = 'ended'
                """,
                session_id,
                coach_id,
            )
        if ended:
            return {
                "ok": True,
                "session_id": str(ended["id"]),
                "state": "ended",
                "already": True,
            }
        return {"ok": False, "reason": "not_found", "code": 404}
    from app.services.studio_meter import add_session_minutes, post_session_billing, session_minutes

    mins = session_minutes(row["started_at"], row["ended_at"])
    await add_session_minutes(db_pool, str(row["show_id"]), mins)
    try:
        billed = await post_session_billing(db_pool, str(row["show_id"]), coach_id, mins)
    except Exception as exc:
        logger.warning("studio post_session_billing: %s", exc)
        billed = {"ok": False, "reason": str(exc)[:80]}
    return {
        "ok": True,
        "session_id": str(row["id"]),
        "state": "ended",
        "session_minutes": mins,
        "billing": billed,
    }


_kept_unplayable: set = set()


async def close_empty_rooms(db_pool) -> int:
    """End rooms with nobody in them. Idle time is not billed. A file that will not play stays on disk."""
    if not db_pool:
        return 0
    async with db_pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id::text AS sid
            FROM studio_sessions
            WHERE state = 'active' AND ended_at IS NULL
              AND started_at < NOW() - INTERVAL '3 hours'
            ORDER BY started_at ASC
            LIMIT 40
            """
        )
    if not rows:
        return 0
    from app.services.studio_livekit import list_room_participants
    from app.services.studio_media_tape import finish_show_tape, tape_slice_count

    closed = 0
    joined_one = False
    async with db_pool.acquire() as conn:
        for row in rows:
            sid = str(row["sid"])
            if sid in _kept_unplayable:
                continue
            people = await list_room_participants(sid)
            if not room_is_empty(people):
                continue
            slices = tape_slice_count(sid)
            if slices and joined_one:
                continue
            if slices:
                joined_one = True
                done = await finish_show_tape(db_pool, sid)
                reason = (done or {}).get("reason") or ""
                if reason == "tape_unplayable":
                    _kept_unplayable.add(sid)
                    continue
                if not (done or {}).get("ready") and reason != "no_parts":
                    continue
            await conn.execute(
                """
                UPDATE studio_sessions
                SET state = 'ended', ended_at = NOW()
                WHERE id = $1::uuid AND state <> 'ended'
                """,
                sid,
            )
            closed += 1
    if closed:
        logger.info("studio closed %s empty rooms", closed)
    return closed


async def append_utterance(
    db_pool, session_id: str, coach_id: str, leg_id: str, text: str
) -> Dict[str, Any]:
    blob = (text or "").strip()
    if not blob:
        return {"ok": False, "reason": "text required", "code": 422}
    from app.services.studio_invariants import inv6_blocks

    if inv6_blocks(blob):
        return {"ok": False, "reason": "INV-6 blocked", "code": 422}
    if not db_pool:
        return {"ok": True, "dry": True, "text": blob}
    import json

    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE session_legs l
            SET utterances_json = COALESCE(l.utterances_json, '[]'::jsonb) || $3::jsonb
            FROM studio_sessions s
            JOIN studio_shows sh ON sh.id = s.show_id
            WHERE l.id = $2::uuid AND l.session_id = s.id
              AND s.id = $1::uuid AND sh.coach_id = $4
            RETURNING l.id
            """,
            session_id,
            leg_id,
            json.dumps([{"text": blob}]),
            coach_id,
        )
    if not row:
        return {"ok": False, "reason": "not_found", "code": 404}
    remember_line(session_id, "HOST", blob)
    return {"ok": True, "leg_id": str(row["id"])}


def _heard_recently(session_id: str, text: str) -> bool:
    """The caption path already stored this line. Do not store it again."""
    from app.services.studio_show_thread import spoken_text

    bare = spoken_text(text)
    if not bare:
        return True
    for line in (_THREAD.get(session_id or "", []) or [])[-6:]:
        body = line.split(": ", 1)[1] if ": " in line else line
        if spoken_text(body) == bare:
            return True
    return False


def remember_line(session_id: str, speaker: str, text: str) -> None:
    line = f"{(speaker or 'HOST').strip()}: {(text or '').strip()}"
    sid = (session_id or "").strip()
    if not sid or len(line) < 8:
        return
    buf = _THREAD.setdefault(sid, [])
    if buf and buf[-1] == line[:_LINE_STORE]:
        return
    buf.append(line[:_LINE_STORE])
    _THREAD[sid] = buf[-_THREAD_MAX:]


def thread_text(session_id: str) -> str:
    return "\n".join(_THREAD.get(session_id or "", []) or [])


def _last_nate_line(session_id: str) -> str:
    for line in reversed(_THREAD.get(session_id or "", []) or []):
        if line.startswith("NATE: "):
            return line[6:]
    return ""


async def _hydrate_thread(db_pool, session_id: str) -> None:
    if not db_pool or thread_text(session_id):
        return
    try:
        async with db_pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT role, utterances_json
                FROM session_legs
                WHERE session_id = $1::uuid
                """,
                session_id,
            )
        for row in rows:
            role = "NATE" if (row["role"] or "") == "cohost_ai" else "HOST"
            raw = row["utterances_json"] or []
            if isinstance(raw, str):
                import json

                raw = json.loads(raw)
            for item in raw[-_THREAD_MAX:]:
                if isinstance(item, dict):
                    remember_line(session_id, str(item.get("t") or role), str(item.get("text") or ""))
                elif item:
                    remember_line(session_id, role, str(item))
        from app.services.studio_show_thread import restore_show

        restore_show(session_id, _THREAD.get(session_id or "", []) or [])
    except Exception as exc:
        logger.warning("studio thread hydrate skipped: %s", exc)


async def _persist_line(db_pool, session_id: str, role: str, speaker: str, text: str) -> None:
    if not db_pool or not session_id or not (text or "").strip():
        return
    import json

    blob = json.dumps([{
        "t": speaker,
        "text": (text or "").strip()[:_LINE_STORE],
        "at": datetime.now(timezone.utc).isoformat(),
    }])
    try:
        async with db_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE session_legs
                SET utterances_json = COALESCE(utterances_json, '[]'::jsonb) || $2::jsonb
                WHERE session_id = $1::uuid AND role = $3
                """,
                session_id,
                blob,
                role,
            )
    except Exception as exc:
        logger.warning("studio thread persist skipped: %s", exc)


async def _iter_spoken_sentences(
    system: str,
    prompt: str,
    max_tokens: int,
    images,
    session_id: str,
    fallback: str,
):
    """Stream the reply and hand each guarded sentence out as it closes."""
    t0 = time.monotonic()
    first_ms = None
    provider = "fallback"
    yielded = 0
    stopped = False

    def stamp() -> None:
        nonlocal first_ms
        if first_ms is None:
            first_ms = round((time.monotonic() - t0) * 1000)

    async def one(piece: str, is_last: bool, prov: str) -> str:
        nonlocal provider, yielded, stopped
        provider = prov or provider
        spoken = guard_spoken_sentence(piece, session_id, is_last)
        if not spoken:
            stopped = True
            if yielded == 0:
                provider = "inv6_filter"
                yielded += 1
                stamp()
                return _BLOCKED_LINE
            return ""
        yielded += 1
        stamp()
        return spoken

    try:
        if images:
            from app.services.nate_inference_router import NateInferenceRouter

            out = await NateInferenceRouter().generate(
                prompt=prompt,
                system=system,
                domain="culture",
                max_tokens=max_tokens,
                images=images or None,
            )
            provider = out.get("provider") or "router"
            parts = take_ready_sentences((out.get("text") or "").strip(), final=True)[0]
            if not parts:
                parts = [fallback]
                provider = "fallback"
            for i, part in enumerate(parts):
                spoken = await one(part, i == len(parts) - 1, provider)
                if spoken:
                    yield spoken, provider
                if stopped:
                    break
        else:
            from app.services.sovereign_chat_client import generate_streaming

            buf = ""
            held = None
            async for delta, prov in generate_streaming(
                system_prompt=system,
                user_message=prompt,
                domain="culture",
                temperature=0.9,
                max_tokens=max_tokens,
            ):
                provider = prov or provider
                buf += delta or ""
                ready, buf = take_ready_sentences(buf, final=False)
                for piece in ready:
                    if held:
                        spoken = await one(held, False, provider)
                        if spoken:
                            yield spoken, provider
                    if stopped:
                        held = None
                        break
                    held = piece
                if stopped:
                    break
                if held and (buf or "").strip():
                    spoken = await one(held, False, provider)
                    if spoken:
                        yield spoken, provider
                    held = None
                    if stopped:
                        break
            if not stopped:
                tail = (buf or "").strip()
                if tail and held:
                    spoken = await one(held, False, provider)
                    if spoken:
                        yield spoken, provider
                    held = None if stopped else tail
                elif tail:
                    held = tail
                if held and not stopped:
                    spoken = await one(held, True, provider)
                    if spoken:
                        yield spoken, provider
    except Exception as exc:
        logger.warning("studio cohost inference skipped: %s", exc)
        if yielded == 0:
            stamp()
            yielded += 1
            provider = "fallback"
            yield fallback, provider
    if yielded == 0:
        stamp()
        yielded += 1
        provider = "fallback"
        yield fallback, provider
    logger.info(
        "studio writer first_sentence_ms=%s whole_ms=%d sentences=%d provider=%s",
        -1 if first_ms is None else first_ms,
        round((time.monotonic() - t0) * 1000),
        yielded,
        provider,
    )


async def cohost_turn(
    db_pool,
    session_id: str,
    text: str,
    speaker: str = "host",
    toss: bool = False,
    callers: int = 0,
    waiting: int = 0,
    event: str = "line",
    realm: str = "",
    realm_blurb: str = "",
    realm_shift: bool = False,
    share_kind: str = "",
    share_note: str = "",
    speech_ended_ms: int = 0,
    sentence_queue=None,
) -> Dict[str, Any]:
    blob = (text or "").strip()
    if not blob:
        empty = {"ok": False, "reason": "text required", "code": 422}
        await _push_turn(sentence_queue, empty)
        return empty
    from app.services.studio_invariants import LN_COHOST_ONAIR, inv6_blocks

    if inv6_blocks(blob):
        blocked = {
            "ok": True,
            "text": (
                "I stay on the knowledge-companion side of this show. "
                "Ask it as a topic for the room, not as a case."
            ),
            "redirect": True,
            "final": True,
        }
        await _push_turn(
            sentence_queue,
            dict(blocked, sentence=blocked["text"], index=0),
        )
        return blocked
    kind = (event or "line").strip().lower()
    if toss:
        kind = "toss"
    if kind == "caption" and not caption_should_ask(blob):
        quiet = {
            "ok": True,
            "text": "",
            "quiet": True,
            "event": "caption",
            "provider": "quiet",
            "final": True,
        }
        await _push_turn(sentence_queue, quiet)
        return quiet
    # Television, a song, or a short breath is not a toss. Answering it
    # pulls the co-host off the show. A toss, an open, and a caller joining
    # are the host handing over the floor, so those still get a reply.
    from app.services.studio_show_thread import hearing as _hearing
    from app.services.studio_show_thread import read_show as _read_show
    from app.services.studio_show_thread import spoken_text as _spoken

    topic = (_read_show(session_id).get("topic") or "") if session_id else ""
    heard = _hearing(blob, topic) if kind in ("caption", "prime", "line") else "bid"
    if heard != "bid":
        if heard == "room" and session_id and not _heard_recently(session_id, blob):
            remember_line(session_id, "ROOM", _spoken(blob))
            await _persist_line(db_pool, session_id, "host", "ROOM", _spoken(blob))
        held = {
            "ok": True,
            "text": "",
            "quiet": True,
            "event": kind,
            "provider": heard,
            "reason": heard,
            "final": True,
        }
        await _push_turn(sentence_queue, held)
        return held
    from app.services.studio_listen_hold import prime_clear, prime_store, prime_take
    from app.services.studio_cohost_share import (
        host_space_block,
        host_space_seen,
        merge_share_note,
        note_has_seen_content,
        share_seen,
        want_host_jpeg,
    )

    sid = str(session_id)
    share_k = (share_kind or "").strip()[:40]
    share_n = (share_note or "").strip()[:4000]
    seen = share_seen(sid)
    share_n = merge_share_note(share_n, seen.get("note") or "")
    jpeg = seen.get("jpeg") or ""
    needs_eyes = share_k.lower() in {
        "screen",
        "image",
        "file",
        "window",
        "document",
        "video",
        "pdf",
    }
    can_see = note_has_seen_content(share_n) or bool(jpeg)
    host = host_space_seen(sid)
    host_jpeg = (host.get("jpeg") or "").strip()
    attach_host = want_host_jpeg(kind, blob, bool(host.get("notable")), jpeg)
    if attach_host:
        jpeg = jpeg or host_jpeg
    images = []
    if jpeg:
        images.append(jpeg)
    if attach_host and host_jpeg and host_jpeg not in images:
        images.append(host_jpeg)
    if kind in ("toss", "open", "caller_join"):
        prime_clear(sid)
    # Screen shares change every second. A primed line without the still is fiction.
    cached_reply = None if kind == "prime" or needs_eyes else prime_take(sid, blob)
    if cached_reply:
        if not _heard_recently(session_id, blob):
            remember_line(session_id, speaker or "HOST", blob)
            await _persist_line(db_pool, session_id, "host", speaker or "HOST", blob)
        primed = {
            "ok": True,
            "text": cached_reply,
            "provider": "prime",
            "toss": bool(toss),
            "event": kind,
            "primed": True,
            "final": True,
        }
        await _push_turn(
            sentence_queue,
            dict(primed, sentence=cached_reply, index=0),
        )
        return primed
    live = max(0, int(callers or 0))
    hold = max(0, int(waiting or 0))
    await _hydrate_thread(db_pool, session_id)
    from app.services.studio_product_brief import (
        PRODUCT_BRIEF,
        SHOW_VOICE,
        asks_app_howto,
    )

    howto = asks_app_howto(blob)
    system = (
        f"You are Little Nate, {LN_COHOST_ONAIR}, live with Big Nate the host. "
        "Radio co-host energy, not therapy. "
        "Track THIS_SHOW moment to moment and answer the latest line. "
        "Finish the thought — do not stop mid-idea. "
        "Talk like a person on a live show: one to a few sentences is fine. "
        "Go longer only when you actually have more to say. Do not pad. "
        "Land on a take more often than a question. "
        "No mirroring their words back, no interviewing.\n\n"
        + SHOW_VOICE
    )
    if howto:
        system += (
            "\n\nThis turn asked how the app works. Use the product notes. "
            "Then return to conversation.\n"
            + PRODUCT_BRIEF
        )
    # The backdrop behind Nate rotates through Thera-world realms during the
    # show. He always knows where he is standing; he only says it out loud when
    # the moment actually wants it.
    realm_name = (realm or "").strip()
    if realm_name:
        system += (
            "\n\nWHERE YOU ARE: The backdrop behind you is a Thera-world realm that "
            "rotates on its own during the show. Let it color your mood only. "
            "Never name the realm, backdrop, or place unless the host asks where you are. "
            "Never announce it as a status update."
        )
        if (realm_blurb or "").strip():
            system += f" Mood of the space: {realm_blurb.strip()[:240]}."
    host_block = host_space_block(host)
    if host_block:
        system += host_block
    if attach_host and host_jpeg:
        system += (
            " A still of the host camera is attached for you only. "
            "The spoken line is the topic. Do not describe the room, backdrop, "
            "or what sits behind him unless they asked what you see."
        )
    room = f"Room: {live} live caller(s), {hold} waiting."
    if realm_name and realm_shift:
        room += " Do not say aloud: The realm just shifted in behind you this second."
    if share_k:
        room += f" On screen: {share_k}."
        if can_see:
            system += (
                f"\n\nON SCREEN ({share_k}): {share_n or 'current screenshot attached'}\n"
                "A still of the share is attached. Quote only text that is actually on screen. "
                "If a label is blurry, say you cannot read that part. "
                "Do not invent titles, quotes, code, or layout. "
                "You look things up and bring stings only when the host asks — "
                "never when a caller asks.\n"
            )
        else:
            system += (
                "\n\nON SCREEN: a share is up, but you have no read on the page yet. "
                "Say you cannot see the page yet. Do not invent titles, quotes, code, or layout. "
                "You look things up and bring stings only when the host asks — "
                "never when a caller asks.\n"
            )
    from app.services.studio_show_thread import (
        apply_turn,
        fresh_notes,
        interpret,
        lookup_query,
        needs_lookup,
        note_citations,
        turn_block,
    )

    move = interpret(sid, speaker or "host", blob)
    fresh = ""
    looked = needs_lookup(speaker or "host", blob)
    if looked:
        found = await fresh_notes(lookup_query(sid, blob))
        logger.info("studio lookup results=%d", len(found or []))
        if found:
            note_citations(sid, found)
            fresh = "\n".join(
                f"- {row.get('title') or 'note'}: {row.get('snippet') or ''}".strip()
                for row in found
            )
    from app.services.studio_public_depth import depth_for_show

    depth = await depth_for_show(db_pool, blob)
    if depth:
        system += "\n\n" + depth
    prior = thread_text(session_id)
    prior_block = f"THIS_SHOW so far:\n{prior}\n\n" if prior else ""
    system += "\n\n" + turn_block(
        sid,
        move,
        host_seen=bool(attach_host and host_jpeg),
        host_note=str((host or {}).get("note") or ""),
        share_seen=bool(can_see and jpeg),
        share_note=share_n,
        fresh=fresh,
        looked=looked,
    )
    if kind == "open":
        prefix = (
            f"{room} Show just went live. Warm hello on whatever they just said. "
            "Do not describe the room or backdrop. Land it on a statement. No app pitch.\n"
        )
    elif kind == "caller_join":
        prefix = f"{room} A caller just joined. Welcome them like a person, once. No product pitch.\n"
    elif kind == "toss":
        prefix = (
            f"{room} TOSS — host handed you the floor. Answer the latest spoken line. "
            "Do not open on the camera, room, or backdrop. React, then say what you think. "
            "Do not default to the app.\n"
        )
    elif kind == "caption" or (
        kind == "prime"
        and ("caller:" in blob.lower() or blob.lower().lstrip().startswith("host:"))
    ):
        prefix = (
            f"{room} Live captions. If this is aimed at you, react like a co-host. "
            "If they are mid-thought, stay quiet or one short reaction. Never trail off mid-idea. "
            "Do not say you just looked something up unless the host asked you to. "
            "No product pitch unless they asked.\n"
        )
    else:
        prefix = (
            f"{room} Live turn from {speaker}. Follow their topic. "
            "React and add your take. Do not pitch unless they asked.\n"
        )
    if howto:
        prefix += (
            "They asked how Little Nate / the app works. One clear breath for clients and coaches. "
            "Land on a statement.\n"
        )
    host_words = len(blob.split())
    if kind == "line" and host_words <= 5 and "?" not in blob:
        prefix += (
            "They only offered a short beat. One short reaction. Do not restart a speech.\n"
        )
    prefix = prior_block + prefix
    reply = (
        "Hey — Little Nate with you. Let's see where this one goes."
        if kind == "open"
        else "Hey, welcome in."
        if kind == "caller_join"
        else "Alright, I'm in."
        if kind == "toss"
        else "I'm with you on that."
    )
    logger.info(
        "studio turn event=%s speech_ended_ms=%s",
        kind,
        int(speech_ended_ms or 0),
    )
    parts = []
    provider = "fallback"
    index = 0
    async for spoken, provider in _iter_spoken_sentences(
        system,
        prefix + blob,
        live_reply_max_tokens(blob, howto),
        images or None,
        session_id,
        reply,
    ):
        parts.append(spoken)
        await _push_turn(
            sentence_queue,
            {
                "ok": True,
                "sentence": spoken,
                "index": index,
                "provider": provider,
                "event": kind,
            },
        )
        index += 1
    reply = " ".join(parts).strip() or reply
    apply_turn(sid, speaker or "host", blob, move, reply)
    if kind == "prime":
        prime_store(sid, blob, reply)
        primed_out = {
            "ok": True,
            "text": reply,
            "provider": provider,
            "toss": False,
            "event": "prime",
            "primed": True,
            "final": True,
        }
        await _push_turn(sentence_queue, primed_out)
        return primed_out
    if not _heard_recently(session_id, blob):
        remember_line(session_id, speaker or "HOST", blob)
        await _persist_line(db_pool, session_id, "host", speaker or "HOST", blob)
    done = {
        "ok": True,
        "text": reply,
        "provider": provider,
        "toss": bool(toss),
        "event": kind,
        "final": True,
    }
    await _push_turn(sentence_queue, done)
    return done


async def synthesize_cohost_line(text: str, voice_router=None, session_id: str = "") -> bytes:
    line = (text or "").strip()
    if not line:
        return b""
    try:
        from app.services.studio_phone_voice import synthesize_studio_voice

        audio = await synthesize_studio_voice(line, session_id=session_id)
        if audio:
            return audio
    except Exception as exc:
        logger.warning("studio speak phone voice skipped: %s", exc)
    if voice_router is None:
        return b""
    try:
        audio = await asyncio.wait_for(
            voice_router.process_text_to_speech(
                line, tts_provider="azure_premium", voice="onyx"
            ),
            timeout=24.0,
        )
        if audio:
            return audio
    except Exception as exc:
        logger.warning("studio speak azure skipped: %s", exc)
    return b""


# Stock lines Whisper writes on a quiet or non-speech clip. A real phrase
# is two or more words that are not one of these. One finished human
# phrase is the turn. A partial guess is not.
_STOCK_CAPTION = re.compile(
    r"^(?:"
    r"thank you|thanks|thanks for watching|"
    r"bye|bye bye|goodbye|good bye|"
    r"you|now|okay|ok|yeah|yes|no|oh|ah|"
    r"hmm+|mm+|uh+|um+|"
    r"see you|see you next time|subscribe"
    r")$",
    re.IGNORECASE,
)
# Outros the hearing engines invent on a clip with no speech.
# "okay", "yes", and "thank you" are not in here: a person says those.
_HALLUCINATION_SENTENCE = re.compile(
    r"^(?:"
    r"thank you(?: very much(?: for watching)?| for watching| so much for watching)?|"
    r"thanks(?: for watching| so much for watching)?|"
    r"bye(?: bye)?|goodbye|good bye|"
    r"see you(?: next time| in the next video)?|"
    r"(?:i'll |i will )see you(?: next time| in the next video)?|"
    r"(?:please )?subscribe(?: to (?:my |our )?channel)?|"
    r"subtitles by .+"
    r")$",
    re.IGNORECASE,
)
# A quiet clip often stacks several outros into one line. Drop it when
# nothing is left after those outros are taken out. "Thank you so much"
# stays, because a person says that.
_OUTRO_CLAUSE = re.compile(
    r"\b(?:"
    r"thank you(?: very much(?: for watching)?| for watching| so much for watching)?|"
    r"thanks(?: for watching| so much for watching)?|"
    r"bye(?: bye)?|goodbye|good bye|"
    r"(?:i'll |i will )?see you(?: next time| in the next video)?|"
    r"(?:please )?subscribe(?: to (?:my |our )?channel)?|"
    r"subtitles by [a-z0-9 ]+"
    r")\b",
    re.IGNORECASE,
)


def _line_is_human(line: str) -> bool:
    raw = re.sub(r"^(?:host|caller)\s*:\s*", "", (line or "").strip(), flags=re.IGNORECASE)
    words = re.findall(r"[A-Za-z']+", raw)
    core = re.sub(r"\s+", " ", " ".join(words)).strip().lower()
    if not core or _STOCK_CAPTION.match(core):
        return False
    if "?" in raw and len(words) >= 2:
        return True
    return len(words) >= 2


def _only_outro(core: str) -> bool:
    rest = _OUTRO_CLAUSE.sub(" ", core or "")
    rest = re.sub(r"[^a-z']+", " ", rest.lower()).strip()
    return rest == "" and bool((core or "").strip())


def _stock_sentence(core: str) -> bool:
    blob = core or ""
    return bool(_HALLUCINATION_SENTENCE.match(blob) or _only_outro(blob))


def strip_hallucinated_sentences(text: str) -> str:
    """Drop invented outros. Keep a real sentence that shares the line."""
    kept = []
    for line in re.split(r"[\n]+", text or ""):
        good = []
        for sent in re.split(r"(?<=[.?!])\s+", line.strip()):
            words = re.findall(r"[A-Za-z']+", sent)
            core = " ".join(words).strip().lower()
            if not sent.strip() or (core and _stock_sentence(core)):
                continue
            good.append(sent.strip())
        if good:
            kept.append(" ".join(good))
    return " ".join(kept).strip()


def caption_is_human(text: str) -> bool:
    """True only when every line is a human phrase, not a Whisper stock line."""
    parts = [p.strip() for p in re.split(r"[\n]+", text or "") if p.strip()]
    if not parts or not all(_line_is_human(p) for p in parts):
        return False
    flat = re.sub(r"\s+", " ", " ".join(parts)).strip().lower()
    chunks = [c.strip(" ,") for c in re.split(r"[.?!]+", flat) if c.strip(" ,")]
    if chunks and all(_stock_sentence(c) for c in chunks):
        return False
    return True


def caption_should_ask(blob: str) -> bool:
    """Answer one closed human phrase. An open fragment stays quiet."""
    if not caption_is_human(blob):
        return False
    if re.search(r"[.?!][\"']?\s*$", (blob or "").strip()):
        return True
    words = re.findall(r"[A-Za-z']+", blob or "")
    return len(words) >= 8


def prepare_caption_audio(audio: bytes, content_type: str) -> tuple:
    """Name a wav by its header, and lift a quiet one so Whisper can hear the words.

    A quiet clip comes back as "Thank you for watching." The samples are scaled
    up before that call. The bytes are not stored.
    """
    raw = audio or b""
    ctype = (content_type or "").split(";")[0].strip().lower()
    peak = -1.0
    rms = -1.0
    if len(raw) > 44 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        ctype = "audio/wav"
        peak = 0.0
        rms = 0.0
        pcm = array.array("h")
        body = raw[44: 44 + ((len(raw) - 44) // 2) * 2]
        try:
            pcm.frombytes(body)
        except Exception:
            pcm = array.array("h")
        if sys.byteorder != "little":
            pcm.byteswap()
        if pcm:
            peak_i = 0
            acc = 0
            for sample in pcm:
                mag = sample if sample >= 0 else -sample
                if mag > peak_i:
                    peak_i = mag
                acc += sample * sample
            peak = peak_i / 32768.0
            rms = math.sqrt(acc / len(pcm)) / 32768.0
            if 0.02 <= peak < 0.45:
                gain = 0.7 / peak
                lifted = array.array("h")
                for sample in pcm:
                    value = int(sample * gain)
                    if value > 32767:
                        value = 32767
                    elif value < -32768:
                        value = -32768
                    lifted.append(value)
                if sys.byteorder != "little":
                    lifted.byteswap()
                raw = raw[:44] + lifted.tobytes()
    return raw, (ctype or "audio/webm"), peak, rms


def caption_is_speech(peak: float, rms: float) -> bool:
    """A measured wav under the lift floor is silence. An unmeasured clip still goes to Whisper."""
    if peak < 0 or rms < 0:
        return True
    return not (peak < 0.02 and rms < 0.008)


def playback_gap_ms(started: int, ended: int):
    """Missing stamps are not a measurement. A playback that began first is a gap of 0."""
    if not started or not ended:
        return None
    gap = int(started) - int(ended)
    return gap if gap >= 0 else 0


def room_is_empty(people: Dict[str, Any]) -> bool:
    if people.get("participants"):
        return False
    if people.get("ok"):
        return True
    try:
        http = int(people.get("http") or 0)
    except (TypeError, ValueError):
        http = 0
    return http in (400, 404)


async def ingest_live_caption(
    audio: bytes,
    speaker: str = "host",
    identity: str = "",
    content_type: str = "audio/webm",
    session_id: str = "",
    db_pool=None,
) -> Dict[str, Any]:
    role = "caller" if (speaker or "").strip().lower() == "caller" else "host"
    if (speaker or "").strip().lower() == "room":
        return {"ok": True, "text": "", "speaker": "room", "addressed": False, "reason": "room_bus"}
    audio, ctype, peak, rms = prepare_caption_audio(audio, content_type)
    if not audio or len(audio) < 400 or not caption_is_speech(peak, rms):
        return {"ok": False, "reason": "no_speech", "speaker": role}
    text = ""
    report = {}
    heard = time.monotonic()
    try:
        from app.services.whisper_stt import transcribe_report

        stt_timeout = min(32.0, max(8.0, len(audio) / 12000.0))
        report = (
            await transcribe_report(
                audio, content_type=ctype, fail_fast=True, timeout_s=stt_timeout
            )
        ) or {}
        text = str(report.get("text") or "")
        no_speech = float(report.get("no_speech_prob") or 0)
        ratio = float(report.get("compression_ratio") or 0)
    except Exception as exc:
        logger.warning("studio caption stt skipped: %s", exc)
        text, no_speech, ratio = "", 1.0, 0.0
    logger.info(
        "studio caption whisper_ms=%d bytes=%d provider=%s peak=%.3f rms=%.3f",
        round((time.monotonic() - heard) * 1000),
        len(audio or b""),
        str(report.get("provider") or "none"),
        peak,
        rms,
    )
    raw = text
    text = strip_hallucinated_sentences(text)
    # Quiet clips come back as "Thank you." or "Bye." Drop them before
    # they are stored or answered. A finished human sentence is kept
    # even when the silence score is high: a long pause in a real line
    # was being thrown away, and Nate then said nothing.
    words = re.findall(r"[A-Za-z']+", text or "")
    human = bool(text) and caption_is_human(text)
    closed = bool(re.search(r"[.?!][\"']?\s*$", (text or "").strip()))
    sure = human and (closed or len(words) >= 6)
    if (not human) or ((no_speech >= 0.6 or ratio >= 2.4) and not sure):
        logger.info(
            "studio caption dropped human=%s words=%d no_speech=%.2f ratio=%.2f raw_chars=%d preview=%s",
            human,
            len(words),
            no_speech,
            ratio,
            len(raw or ""),
            (raw or "")[:80].replace("\n", " "),
        )
        return {"ok": False, "reason": "no_speech", "speaker": role}
    from app.services.studio_show_thread import hearing as _hearing
    from app.services.studio_show_thread import read_show as _read_show

    topic = (_read_show(session_id).get("topic") or "") if session_id else ""
    heard = _hearing(text, topic)
    who = "ROOM" if heard == "room" else ("CALLER" if role == "caller" else "HOST")
    if session_id and not _heard_recently(session_id, text):
        remember_line(session_id, who, text)
        await _persist_line(db_pool, session_id, "host", who, text)
    return {
        "ok": True,
        "text": text,
        "speaker": "room" if heard == "room" else role,
        "addressed": heard == "bid",
        "identity": (identity or "").strip(),
    }


def reject_guest_video(role: str, video_track_key: str) -> Dict[str, Any]:
    if guest_video_allowed(role, video_track_key or None):
        return {"ok": True}
    return {"ok": False, "reason": "INV-2 guest video forbidden", "code": 422}


async def _preflight() -> Dict[str, Any]:
    try:
        from app.services.voice_admission import VoiceAdmission

        adm = VoiceAdmission()
        if hasattr(adm, "can_admit"):
            ok = await adm.can_admit("studio")
            if ok is False:
                return {"ok": False, "reason": "capacity", "code": 429}
    except Exception as exc:
        logger.warning("studio preflight admission skipped: %s", exc)
    return {"ok": True, "capacity": "reserved_or_open"}
