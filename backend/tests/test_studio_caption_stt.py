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


def test_stock_loop_is_not_a_human_line():
    loop = "Thank you very much. " * 8
    assert caption_is_human(loop) is False
    assert caption_should_ask(loop) is False
    assert caption_is_human("Can you hear me?") is True
    assert caption_is_human("Thank you, I can hear you now.") is True
    assert caption_is_human("Thank you.") is False
