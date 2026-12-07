"""
Azure Whisper STT — speech-to-text via the nate-whisper deployment.

Uses the Azure OpenAI Whisper API (not the Realtime WebSocket) for
cost-effective transcription. This is the cheap voice path for
Threshold and Inner Chamber tiers.

Cost: ~$0.006 per minute of audio (vs Realtime at ~$0.06/min).
"""

import asyncio
import io
import logging
import os
import re
import time
from typing import Optional

import httpx

_logger = logging.getLogger("whisper_stt")

_AZURE_ENDPOINT = os.getenv(
    "AZURE_WHISPER_ENDPOINT",
    os.getenv("AZURE_OPENAI_ENDPOINT", ""),
).rstrip("/")

_AZURE_KEY = os.getenv(
    "AZURE_WHISPER_KEY",
    os.getenv("AZURE_API_KEY", ""),
)

_DEPLOYMENT = os.getenv("AZURE_WHISPER_DEPLOYMENT", "nate-whisper")
_API_VERSION = os.getenv("AZURE_WHISPER_API_VERSION", "2024-06-01")

# QUANTUM-CRYSTAL-ARCH — serialize Whisper to avoid S0 429 storms (LN-Observer)
_STT_LOCK = asyncio.Lock()
_WORKERS_STT_LOCK = asyncio.Lock()
_STT_MIN_INTERVAL_S = float(os.getenv("WHISPER_MIN_INTERVAL_S", "1.25"))
_STT_LAST_AT = 0.0
_STT_MAX_RETRIES = int(os.getenv("WHISPER_MAX_RETRIES", "3"))
# A 7s speech clip took 7.9s. 8s was cutting the reply off.
_WORKERS_STT_TIMEOUT_S = 20.0
_WORKERS_STT_MAX_BYTES = 3_000_000
_workers_waiting = False
_FALLBACK_HTTP = {429, 500, 502, 503, 504}


def is_whisper_configured() -> bool:
    return bool(_AZURE_ENDPOINT and _AZURE_KEY and _DEPLOYMENT)


def _transcription_url() -> str:
    return (
        f"{_AZURE_ENDPOINT}/openai/deployments/{_DEPLOYMENT}"
        f"/audio/transcriptions?api-version={_API_VERSION}"
    )


async def transcribe(
    audio_data: bytes,
    *,
    language: str = "en",
    content_type: str = "audio/webm",
    prompt: Optional[str] = None,
    fail_fast: bool = False,
    timeout_s: Optional[float] = None,
) -> Optional[str]:
    """
    Transcribe audio bytes to text via Azure Whisper.

    Accepts any format Whisper supports: webm, mp3, mp4, wav, ogg, flac.
    Returns the transcribed text, or None on failure.
    """
    if not is_whisper_configured():
        _logger.warning("Whisper STT not configured — missing endpoint/key/deployment")
        return None

    if not audio_data or len(audio_data) < 100:
        return None

    ext_map = {
        "audio/webm": "audio.webm",
        "audio/wav": "audio.wav",
        "audio/mp3": "audio.mp3",
        "audio/ogg": "audio.ogg",
        "audio/flac": "audio.flac",
        "audio/mp4": "audio.mp4",
        "audio/mpeg": "audio.mp3",
        "video/mp4": "video.mp4",
        "video/quicktime": "video.mov",
        "video/webm": "video.webm",
    }
    filename = ext_map.get(content_type, "audio.webm")

    form_data = {
        "file": (filename, io.BytesIO(audio_data), content_type),
        "language": (None, language),
        "response_format": (None, "text"),
    }
    if prompt:
        form_data["prompt"] = (None, prompt)

    headers = {"api-key": _AZURE_KEY}

    global _STT_LAST_AT
    async with _STT_LOCK:
        # Pace calls so Observer chunk storms don't 429 the S0 tier
        gap = time.monotonic() - _STT_LAST_AT
        if gap < _STT_MIN_INTERVAL_S:
            await asyncio.sleep(_STT_MIN_INTERVAL_S - gap)

        last_err = ""
        retries = 1 if fail_fast else _STT_MAX_RETRIES
        http_timeout = 8.0 if fail_fast else 120.0
        if timeout_s is not None:
            try:
                http_timeout = max(8.0, float(timeout_s))
            except (TypeError, ValueError):
                pass
        for attempt in range(retries):
            try:
                async with httpx.AsyncClient(timeout=http_timeout) as client:
                    resp = await client.post(
                        _transcription_url(),
                        headers=headers,
                        files=form_data,
                    )
                _STT_LAST_AT = time.monotonic()

                if resp.status_code == 200:
                    text = resp.text.strip()
                    if text:
                        _logger.debug(
                            "Whisper STT: %d bytes → %d chars",
                            len(audio_data), len(text),
                        )
                        return text
                    return None

                last_err = f"HTTP {resp.status_code} — {resp.text[:200]}"
                if resp.status_code == 429 and (not fail_fast) and attempt + 1 < retries:
                    # Retry-After header or exponential backoff
                    ra = resp.headers.get("Retry-After")
                    try:
                        wait_s = float(ra) if ra else (1.5 * (2 ** attempt))
                    except ValueError:
                        wait_s = 1.5 * (2 ** attempt)
                    wait_s = min(max(wait_s, 1.0), 20.0)
                    _logger.warning(
                        "Whisper STT 429 — backoff %.1fs (attempt %d/%d)",
                        wait_s, attempt + 1, _STT_MAX_RETRIES,
                    )
                    await asyncio.sleep(wait_s)
                    continue

                _logger.warning("Whisper STT failed: %s", last_err)
                return None

            except httpx.TimeoutException:
                _logger.warning(
                    "Whisper STT timeout for %d bytes of audio", len(audio_data)
                )
                return None
            except Exception as e:
                _logger.warning("Whisper STT error: %s", e)
                return None

        _logger.warning("Whisper STT exhausted retries: %s", last_err)
        return None


def _workers_whisper_url() -> str:
    """Hearing model, not the chat completions address."""
    account = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    if not account:
        match = re.search(r"/accounts/([^/]+)/ai/", os.getenv("WORKERS_AI_URL") or "")
        account = match.group(1) if match else ""
    if not account:
        return ""
    return (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{account}/ai/run/@cf/openai/whisper"
    )


def _workers_signals(text: str) -> dict:
    """This engine returns no silence score. Estimate one from the text.

    Non-Latin text and a line that repeats itself are treated as no speech.
    The studio caption log is the record that audio was sent to Cloudflare.
    The bytes are not written to disk or the database.
    """
    letters = [ch for ch in text if ch.isalpha()]
    latin = sum(1 for ch in letters if "a" <= ch.lower() <= "z")
    no_speech = 0.0
    if not letters or (latin / len(letters)) < 0.5:
        no_speech = 0.95
    words = re.findall(r"[a-z']+", text.lower())
    ratio = (len(words) / len(set(words))) if words else 0.0
    if len(words) >= 8 and ratio >= 2.4:
        no_speech = max(no_speech, 0.9)
    return {
        "text": text,
        "no_speech_prob": round(no_speech, 3),
        "compression_ratio": round(ratio, 3),
        "provider": "workers_ai",
    }


async def _workers_whisper_report(
    audio_data: bytes,
    content_type: str = "audio/webm",
) -> Optional[dict]:
    """Azure refused this clip, so Cloudflare Whisper hears it.

    One clip may be in flight and one may wait. A third is dropped so a
    burst cannot pile up. Audio goes to Cloudflare only, and is not stored.
    """
    global _workers_waiting
    token = (os.getenv("WORKERS_AI_TOKEN") or "").strip()
    url = _workers_whisper_url()
    if not token or not url or not audio_data:
        return None
    if len(audio_data) > _WORKERS_STT_MAX_BYTES:
        _logger.warning("Whisper workers fallback skipped: clip too large")
        return None
    if _WORKERS_STT_LOCK.locked() and _workers_waiting:
        _logger.warning("Whisper workers fallback dropped: one clip is already waiting")
        return None
    if _WORKERS_STT_LOCK.locked():
        _workers_waiting = True
    acquired = False
    try:
        await asyncio.wait_for(_WORKERS_STT_LOCK.acquire(), _WORKERS_STT_TIMEOUT_S)
        acquired = True
    except asyncio.TimeoutError:
        _logger.warning("Whisper workers fallback dropped: wait expired")
        return None
    finally:
        _workers_waiting = False
    try:
        try:
            async with httpx.AsyncClient(timeout=_WORKERS_STT_TIMEOUT_S) as client:
                resp = await client.post(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    json={"audio": list(audio_data), "language": "en"},
                )
        except Exception as exc:
            _logger.warning("Whisper workers fallback failed: %s", type(exc).__name__)
            return None
        if resp.status_code != 200:
            _logger.warning("Whisper workers fallback HTTP %s", resp.status_code)
            return None
        try:
            data = resp.json()
        except Exception:
            return None
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            return None
        text = str(result.get("text") or "").strip()
        if not text:
            return None
        heard = _workers_signals(text)
        _logger.warning("Whisper workers fallback used chars=%d", len(text))
        return heard
    finally:
        if acquired:
            _WORKERS_STT_LOCK.release()


def _speech_metrics(payload: dict) -> dict:
    """Pull the transcript plus the signals that mark a non-speech clip."""
    text = str(payload.get("text") or "").strip()
    probs = []
    ratios = []
    parts = []
    for seg in payload.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        bit = str(seg.get("text") or "").strip()
        if bit:
            parts.append(bit)
        if seg.get("no_speech_prob") is not None:
            try:
                probs.append(float(seg["no_speech_prob"]))
            except (TypeError, ValueError):
                pass
        if seg.get("compression_ratio") is not None:
            try:
                ratios.append(float(seg["compression_ratio"]))
            except (TypeError, ValueError):
                pass
    no_speech = (sum(probs) / len(probs)) if probs else 0.0
    ratio = max(ratios) if ratios else 0.0
    if not text and parts:
        text = " ".join(parts).strip()
    return {"text": text, "no_speech_prob": no_speech, "compression_ratio": ratio}


async def transcribe_report(
    audio_data: bytes,
    *,
    language: str = "en",
    content_type: str = "audio/webm",
    fail_fast: bool = False,
    timeout_s: Optional[float] = None,
) -> Optional[dict]:
    """One Whisper call that also reports whether the clip was speech.

    Temperature stays at 0 and no prompt is sent. A prompt is what makes
    Whisper recite stock lines ("Thank you.", "Bye.") on a quiet clip.
    """
    import json

    if not is_whisper_configured() or not audio_data or len(audio_data) < 100:
        return None

    ext_map = {
        "audio/webm": "audio.webm",
        "audio/wav": "audio.wav",
        "audio/mp3": "audio.mp3",
        "audio/ogg": "audio.ogg",
        "audio/flac": "audio.flac",
        "audio/mp4": "audio.mp4",
        "audio/mpeg": "audio.mp3",
        "video/mp4": "video.mp4",
        "video/quicktime": "video.mov",
        "video/webm": "video.webm",
    }
    filename = ext_map.get(content_type, "audio.webm")
    form_data = {
        "file": (filename, io.BytesIO(audio_data), content_type),
        "language": (None, language),
        "response_format": (None, "verbose_json"),
        "temperature": (None, "0"),
    }
    headers = {"api-key": _AZURE_KEY}

    global _STT_LAST_AT
    async with _STT_LOCK:
        gap = time.monotonic() - _STT_LAST_AT
        if gap < _STT_MIN_INTERVAL_S:
            await asyncio.sleep(_STT_MIN_INTERVAL_S - gap)
        http_timeout = 8.0 if fail_fast else 120.0
        if timeout_s is not None:
            try:
                http_timeout = max(8.0, float(timeout_s))
            except (TypeError, ValueError):
                pass
        refused = 0
        transport_failed = False
        try:
            async with httpx.AsyncClient(timeout=http_timeout) as client:
                resp = await client.post(
                    _transcription_url(),
                    headers=headers,
                    files=form_data,
                )
            _STT_LAST_AT = time.monotonic()
        except Exception as exc:
            _logger.warning("Whisper STT report failed: %s", type(exc).__name__)
            transport_failed = True
            resp = None
        if not transport_failed and resp is not None and resp.status_code == 200:
            body = (resp.text or "").strip()
            if not body:
                return None
            try:
                heard = _speech_metrics(json.loads(body))
            except Exception:
                heard = {"text": body, "no_speech_prob": 0.0, "compression_ratio": 0.0}
            heard["provider"] = "azure"
            return heard
        if not transport_failed and resp is not None:
            refused = resp.status_code
            _logger.warning(
                "Whisper STT failed: HTTP %s — %s",
                resp.status_code,
                (resp.text or "")[:200],
            )
    if transport_failed or refused in _FALLBACK_HTTP:
        fallback = await _workers_whisper_report(audio_data, content_type)
        if fallback:
            return fallback
    return None


async def transcribe_chunked(
    audio_data: bytes,
    *,
    chunk_seconds: int = 30,
    sample_rate: int = 16000,
    language: str = "en",
    content_type: str = "audio/wav",
) -> Optional[str]:
    """
    Transcribe longer audio by splitting into chunks and concatenating results.
    For audio under 30s, delegates directly to transcribe().
    """
    estimated_bytes_per_second = sample_rate * 2
    chunk_size = chunk_seconds * estimated_bytes_per_second

    if len(audio_data) <= chunk_size:
        return await transcribe(audio_data, language=language, content_type=content_type)

    chunks = []
    offset = 0
    while offset < len(audio_data):
        chunks.append(audio_data[offset:offset + chunk_size])
        offset += chunk_size

    tasks = [
        transcribe(chunk, language=language, content_type=content_type)
        for chunk in chunks
    ]
    results = await asyncio.gather(*tasks)

    texts = [r for r in results if r]
    return " ".join(texts) if texts else None
