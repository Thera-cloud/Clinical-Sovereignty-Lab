"""Empty rooms, silence, the spoken bounce, and the playback gap."""

import base64
import hashlib

from app.services.studio_livekit import _body_hash_matches
from app.services.studio_product_brief import sanitize_onair
from app.services.studio_session_service import (
    caption_is_speech,
    playback_gap_ms,
    room_is_empty,
)
from app.services.voice_admission import VoiceAdmission


def test_how_about_you_is_not_spoken():
    spoken = sanitize_onair("That vote was close. How about you?")
    assert "how about you" not in spoken.lower()
    assert "vote" in spoken.lower()


def test_silence_stays_off_whisper_and_a_webm_clip_still_goes():
    assert caption_is_speech(0.001, 0.0004) is False
    assert caption_is_speech(0.05, 0.01) is True
    assert caption_is_speech(-1.0, -1.0) is True


def test_playback_gap_is_zero_when_playback_began_first():
    assert playback_gap_ms(0, 100) is None
    assert playback_gap_ms(100, 200) == 0
    assert playback_gap_ms(500, 200) == 300


def test_a_live_room_is_not_empty_and_a_missing_room_is():
    assert room_is_empty({"ok": True, "participants": []}) is True
    assert room_is_empty({"ok": True, "participants": [{"identity": "host"}]}) is False
    assert room_is_empty({"ok": False, "http": 0}) is False
    assert room_is_empty({"ok": False, "http": 404}) is True


def test_studio_can_import_voice_admission():
    assert VoiceAdmission().can_admit


def test_webhook_accepts_the_livekit_body_hash():
    raw = b'{"event":"egress_ended"}'
    digest = hashlib.sha256(raw).digest()
    assert _body_hash_matches(base64.b64encode(digest).decode(), raw)
    assert _body_hash_matches(digest.hex(), raw)
    assert _body_hash_matches("nope", raw) is False
