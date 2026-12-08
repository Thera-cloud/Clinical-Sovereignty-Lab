"""A refused Whisper clip is heard by the second engine. Stock loops are not."""

import asyncio

import app.services.whisper_stt as stt
from app.services.studio_session_service import caption_is_human, caption_should_ask


class _Resp:
    def __init__(self, status, text="", payload=None):
        self.status_code = status
        self.text = text
        self._payload = payload or {}

    def json(self):
        return self._payload


class _Client:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, url, headers=None, files=None, json=None):
        _Client.calls.append(url)
        if "/ai/run/" in url:
            return _Resp(200, payload={
                "success": True,
                "result": {"text": "Can you hear me now", "word_count": 5},
            })
        return _Resp(429, '{"error":{"code":"RateLimitReached"}}')


def test_refused_clip_uses_the_second_engine(monkeypatch):
    _Client.calls = []
    monkeypatch.setattr(stt, "is_whisper_configured", lambda: True)
    monkeypatch.setattr(stt, "_AZURE_KEY", "test-key")
    monkeypatch.setattr(stt, "_transcription_url", lambda: "https://example.test/deployments/nate-whisper/audio/transcriptions")
    monkeypatch.setattr(stt, "_workers_whisper_url", lambda: "https://example.test/ai/run/@cf/openai/whisper")
    monkeypatch.setenv("WORKERS_AI_TOKEN", "test-token")
    monkeypatch.setattr(stt, "_STT_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(stt.httpx, "AsyncClient", _Client)
    report = asyncio.run(stt.transcribe_report(b"x" * 200, fail_fast=True))
    assert report["provider"] == "workers_ai"
    assert report["text"] == "Can you hear me now"
    assert any("/ai/run/" in url for url in _Client.calls)
    assert _Client.calls[0].endswith("transcriptions")


def test_azure_success_does_not_call_the_second_engine(monkeypatch):
    class _AzureOnly(_Client):
        async def post(self, url, headers=None, files=None, json=None):
            _Client.calls.append(url)
            return _Resp(200, '{"text":"I am here","segments":[{"no_speech_prob":0.1,"compression_ratio":1.2}]}')

    _Client.calls = []
    monkeypatch.setattr(stt, "is_whisper_configured", lambda: True)
    monkeypatch.setattr(stt, "_AZURE_KEY", "test-key")
    monkeypatch.setattr(stt, "_transcription_url", lambda: "https://example.test/deployments/nate-whisper/audio/transcriptions")
    monkeypatch.setattr(stt, "_STT_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(stt.httpx, "AsyncClient", _AzureOnly)
    report = asyncio.run(stt.transcribe_report(b"x" * 200, fail_fast=True))
    assert report["provider"] == "azure"
    assert report["text"] == "I am here"
    assert all("/ai/run/" not in url for url in _Client.calls)


def test_other_refusal_is_dropped(monkeypatch):
    class _Bad(_Client):
        async def post(self, url, headers=None, files=None, json=None):
            _Client.calls.append(url)
            return _Resp(400, "bad audio")

    _Client.calls = []
    monkeypatch.setattr(stt, "is_whisper_configured", lambda: True)
    monkeypatch.setattr(stt, "_AZURE_KEY", "test-key")
    monkeypatch.setattr(stt, "_transcription_url", lambda: "https://example.test/deployments/nate-whisper/audio/transcriptions")
    monkeypatch.setattr(stt, "_STT_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(stt.httpx, "AsyncClient", _Bad)
    assert asyncio.run(stt.transcribe_report(b"x" * 200, fail_fast=True)) is None
    assert len(_Client.calls) == 1


def _arm(monkeypatch, client):
    _Client.calls = []
    monkeypatch.setattr(stt, "is_whisper_configured", lambda: True)
    monkeypatch.setattr(stt, "_AZURE_KEY", "test-key")
    monkeypatch.setattr(stt, "_transcription_url", lambda: "https://example.test/deployments/nate-whisper/audio/transcriptions")
    monkeypatch.setattr(stt, "_workers_whisper_url", lambda: "https://example.test/ai/run/@cf/openai/whisper")
    monkeypatch.setenv("WORKERS_AI_TOKEN", "test-token")
    monkeypatch.setattr(stt, "_STT_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(stt, "_workers_waiting", False)
    monkeypatch.setattr(stt.httpx, "AsyncClient", client)


def test_server_error_and_timeout_use_the_second_engine(monkeypatch):
    class _Down(_Client):
        async def post(self, url, headers=None, files=None, json=None):
            _Client.calls.append(url)
            if "/ai/run/" in url:
                return _Resp(200, payload={"result": {"text": "I am still here"}})
            if len(_Client.calls) == 1:
                return _Resp(503, "unavailable")
            raise stt.httpx.TimeoutException("timed out")

    _arm(monkeypatch, _Down)
    first = asyncio.run(stt.transcribe_report(b"x" * 200, fail_fast=True))
    assert first["provider"] == "workers_ai"
    assert first["text"] == "I am still here"
    second = asyncio.run(stt.transcribe_report(b"y" * 200, fail_fast=True))
    assert second["provider"] == "workers_ai"
    assert sum("/ai/run/" in url for url in _Client.calls) == 2


def test_a_third_refused_clip_is_dropped(monkeypatch):
    gate = {}

    class _Slow(_Client):
        async def post(self, url, headers=None, files=None, json=None):
            _Client.calls.append(url)
            if "/ai/run/" in url:
                await gate["open"].wait()
                return _Resp(200, payload={"result": {"text": "heard"}})
            return _Resp(429, "rate")

    _arm(monkeypatch, _Slow)

    async def run():
        gate["open"] = asyncio.Event()
        stt._WORKERS_STT_LOCK = asyncio.Lock()
        stt._workers_waiting = False
        first = asyncio.create_task(stt.transcribe_report(b"a" * 200, fail_fast=True))
        for _ in range(50):
            if any("/ai/run/" in url for url in _Client.calls):
                break
            await asyncio.sleep(0.01)
        second = asyncio.create_task(stt.transcribe_report(b"b" * 200, fail_fast=True))
        await asyncio.sleep(0.05)
        third = await stt.transcribe_report(b"c" * 200, fail_fast=True)
        gate["open"].set()
        return await first, await second, third

    first, second, third = asyncio.run(run())
    assert first["text"] == "heard"
    assert second["text"] == "heard"
    assert third is None


def test_repeated_and_non_latin_text_is_not_speech():
    loop = stt._workers_signals("Thank you. " * 12)
    assert loop["no_speech_prob"] >= 0.6
    foreign = stt._workers_signals("ご視聴ありがとうございました")
    assert foreign["no_speech_prob"] >= 0.6
    said = stt._workers_signals("Can you hear me now")
    assert said["no_speech_prob"] == 0.0
    assert said["provider"] == "workers_ai"


def test_a_real_sentence_survives_a_high_silence_score(monkeypatch):
    import app.services.studio_session_service as sess

    box = {
        "text": "Can you hear me now? I want to talk about the week.",
        "no_speech_prob": 0.86,
        "compression_ratio": 2.8,
    }

    async def fake(audio, content_type="", fail_fast=True, timeout_s=None):
        return dict(box, provider="azure")

    monkeypatch.setattr("app.services.whisper_stt.transcribe_report", fake)
    kept = asyncio.run(sess.ingest_live_caption(b"z" * 800, session_id=""))
    assert kept["ok"] is True
    assert "hear me" in kept["text"]
    box["text"] = "Hello there"
    box["no_speech_prob"] = 0.9
    box["compression_ratio"] = 1.1
    dropped = asyncio.run(sess.ingest_live_caption(b"z" * 800, session_id=""))
    assert dropped["ok"] is False
    assert dropped["reason"] == "no_speech"


def test_a_quiet_wav_is_lifted_before_it_is_heard():
    import array
    from app.services.studio_session_service import prepare_caption_audio

    pcm = array.array("h", [800, -800, 400, -400] * 120)
    body = pcm.tobytes()
    header = b"RIFF" + (36 + len(body)).to_bytes(4, "little") + b"WAVEfmt "
    header += (16).to_bytes(4, "little") + (1).to_bytes(2, "little")
    header += (1).to_bytes(2, "little") + (16000).to_bytes(4, "little")
    header += (32000).to_bytes(4, "little") + (2).to_bytes(2, "little")
    header += (16).to_bytes(2, "little") + b"data" + len(body).to_bytes(4, "little")
    lifted, ctype, peak, _rms = prepare_caption_audio(header + body, "application/octet-stream")
    assert ctype == "audio/wav"
    assert peak < 0.45
    heard = array.array("h")
    heard.frombytes(lifted[44:])
    assert max(abs(s) for s in heard) > 800


def test_stock_loop_is_not_a_human_line():
    loop = "Thank you very much. " * 8
    assert caption_is_human(loop) is False
    assert caption_should_ask(loop) is False
    assert caption_is_human("Can you hear me?") is True
    assert caption_is_human("Thank you, I can hear you now.") is True
    assert caption_is_human("Thank you.") is False
    assert caption_is_human("Okay. Thank you.") is True
    assert caption_is_human("Yes. No.") is True
    assert caption_is_human("Yeah. Okay. Bye.") is True
    assert caption_is_human("Thank you for watching. Thank you for watching.") is False
    assert caption_is_human("Thank you so much for watching!") is False
    assert caption_is_human("Please subscribe to my channel.") is False
    assert caption_is_human("I'll see you in the next video.") is False
    assert caption_is_human("Thank you so much.") is True
    assert caption_is_human("Thank you very much for watching.") is False
    assert caption_is_human(
        "Thank you very much for watching, see you in the next video, bye bye!"
    ) is False
    from app.services.studio_session_service import strip_hallucinated_sentences as _strip
    assert _strip("Thank you very much for watching, see you in the next video, bye bye!") == ""
    assert _strip("Thank you very much for watching. Can you hear me?") == "Can you hear me?"
    assert caption_is_human("Thank you for watching. Can you hear me?") is True
    from app.services.studio_session_service import strip_hallucinated_sentences
    assert strip_hallucinated_sentences("Thank you for watching. Can you hear me?") == "Can you hear me?"


def test_room_talk_keeps_a_barge_and_a_real_pause():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[2] / "mobile/web/studio_nate_room.html").read_text()
    assert "Safari captions the host mic" in html
    assert "TALK_BARGE_RMS" in html
    assert "TALK_PREROLL_MS = 400" in html
    assert "function finishTalkClip" in html
    assert "function retargetTalkMic" in html
    assert "speechEndedAt = Date.now() - LISTEN_SILENCE_MS" in html
    assert "armListenCommit(true)" in html
    assert "talk.wav" in html
    assert "audio/wav" in html
    assert "function captionIsHallucination" in html
    assert ", 2000);" not in html
    assert "if (nateSpeaking) return;" not in html
    assert "def room_asset_version" in (
        Path(__file__).resolve().parents[2] / "backend/app/services/studio_livekit.py"
    ).read_text()
