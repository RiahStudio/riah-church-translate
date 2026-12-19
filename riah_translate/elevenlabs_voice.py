"""Optional ElevenLabs low-latency voice translation for phone listening (/listen).

Churches can run Riah Church Translate 100% free and offline using built-in Kokoro, Piper, and
Meta MMS neural voices. When a church (or Riah Studio) configures an ElevenLabs API key, this
module synthesizes each finished sermon line ONCE per language using ElevenLabs Flash v2.5
(~75 ms latency, 32 languages including Thai, Chinese, English, Spanish, French, Portuguese,
Korean, Japanese, Vietnamese, Indonesian, Tagalog, Hindi, Arabic, Russian, German) and caches
the clip for every phone on church Wi-Fi.

Privacy & safety:
- API key is read from the church's local settings or ELEVENLABS_API_KEY env var, never logged,
  never sent to clients, and never included in problem reports.
- If ElevenLabs is unreachable or out of credits mid-sermon, the caller automatically falls back
  to the offline neural voice or the phone's built-in speech engine so audio never stops.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://api.elevenlabs.io/v1"
DEFAULT_MODEL = "eleven_flash_v2_5"
DEFAULT_FORMAT = "mp3_44100_64"      # ~8 KB/sec: crisp voice, instant over church Wi-Fi
TIMEOUT = 15

# Languages supported by ElevenLabs eleven_flash_v2_5 (mapped to our app language codes).
SUPPORTED_LANGS = {
    "en", "th", "zh", "zh-TW", "es", "fr", "de", "pt", "ru", "ja", "ko", "hi", "id", "vi", "tl",
    "ita_Latn", "nld_Latn", "pol_Latn", "tur_Latn", "arb_Arab", "swe_Latn", "nob_Latn", "dan_Latn",
    "fin_Latn", "ces_Latn", "ell_Grek", "hun_Latn", "ron_Latn", "ukr_Cyrl", "bul_Cyrl", "hrv_Latn",
    "slk_Latn", "zsm_Latn", "tam_Taml",
}

# ISO-639-1 hints passed to Flash v2.5 when helpful (improves Thai/CJK/non-Latin pronunciation).
_ISO = {
    "en": "en", "th": "th", "zh": "zh", "zh-TW": "zh", "es": "es", "fr": "fr", "de": "de",
    "pt": "pt", "ru": "ru", "ja": "ja", "ko": "ko", "hi": "hi", "id": "id", "vi": "vi", "tl": "fil",
    "ita_Latn": "it", "nld_Latn": "nl", "pol_Latn": "pl", "tur_Latn": "tr", "arb_Arab": "ar",
    "swe_Latn": "sv", "nob_Latn": "no", "dan_Latn": "da", "fin_Latn": "fi", "ces_Latn": "cs",
    "ell_Grek": "el", "hun_Latn": "hu", "ron_Latn": "ro", "ukr_Cyrl": "uk", "bul_Cyrl": "bg",
    "hrv_Latn": "hr", "slk_Latn": "sk", "zsm_Latn": "ms", "tam_Taml": "ta",
}

_cache_lock = threading.Lock()
_voices_cache: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 600.0


def resolve_key(saved_key: str | None = None) -> str:
    """The ElevenLabs API key from local settings, or the machine's environment."""
    for candidate in (saved_key, os.environ.get("ELEVENLABS_API_KEY"), os.environ.get("ELEVENLABS_API_KEY_LNS")):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def supports(lang: str) -> bool:
    return lang in SUPPORTED_LANGS


def list_voices(api_key: str, *, base_url: str | None = None, opener=urllib.request.urlopen,
                fresh: bool = False) -> list[dict]:
    """Fetch available voices from the ElevenLabs account. Custom/cloned voices come first."""
    base_url = base_url or BASE_URL
    key = resolve_key(api_key)
    if not key:
        return []
    cache_key = f"{base_url}|{hash(key)}"
    now = time.monotonic()
    if not fresh:
        with _cache_lock:
            hit = _voices_cache.get(cache_key)
            if hit and now - hit[0] < _CACHE_TTL:
                return list(hit[1])
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/voices",
        headers={"xi-api-key": key, "Accept": "application/json", "User-Agent": "RiahChurchTranslate"},
    )
    with opener(req, timeout=TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8"))
    raw = data.get("voices") or []
    # Put custom / cloned / studio voices at the top so church / Riah voices are effortless to pick.
    order = {"cloned": 0, "professional": 1, "generated": 2, "premade": 3}
    voices = []
    for v in raw:
        vid = v.get("voice_id")
        name = v.get("name")
        if not vid or not name:
            continue
        cat = str(v.get("category") or "premade").lower()
        labels = v.get("labels") if isinstance(v.get("labels"), dict) else {}
        voices.append({
            "id": str(vid),
            "name": str(name),
            "category": cat,
            "accent": str(labels.get("accent") or ""),
            "gender": str(labels.get("gender") or ""),
        })
    voices.sort(key=lambda x: (order.get(x["category"], 4), x["name"].lower()))
    with _cache_lock:
        _voices_cache[cache_key] = (now, voices)
    return list(voices)


def synthesize(text: str, voice_id: str, api_key: str, *, lang: str | None = None,
               model_id: str = DEFAULT_MODEL, output_format: str = DEFAULT_FORMAT,
               speed: float = 1.0, stability: float = 0.55, similarity: float = 0.78,
               base_url: str | None = None, opener=urllib.request.urlopen) -> tuple[bytes, str]:
    """Synthesize one sentence via ElevenLabs Flash v2.5. Returns (audio_bytes, content_type)."""
    base_url = base_url or BASE_URL
    key = resolve_key(api_key)
    if not key:
        raise RuntimeError("No ElevenLabs API key is set.")
    if not voice_id:
        raise RuntimeError("Pick an ElevenLabs voice first.")
    clean = (text or "").strip()
    if not clean:
        raise RuntimeError("Nothing to speak.")
    qs = urllib.parse.urlencode({"output_format": output_format})
    url = f"{base_url.rstrip('/')}/text-to-speech/{urllib.parse.quote(str(voice_id), safe='')}?{qs}"
    body = {
        "text": clean,
        "model_id": model_id or DEFAULT_MODEL,
        "voice_settings": {
            "stability": max(0.0, min(1.0, float(stability if stability is not None else 0.55))),
            "similarity_boost": max(0.0, min(1.0, float(similarity if similarity is not None else 0.78))),
            "speed": max(0.7, min(1.2, float(speed or 1.0))),
        },
    }
    iso = _ISO.get(lang or "")
    if iso:
        body["language_code"] = iso
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "xi-api-key": key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "User-Agent": "RiahChurchTranslate",
        },
        method="POST",
    )
    try:
        with opener(req, timeout=TIMEOUT) as r:
            audio = r.read()
            ctype = (r.headers.get("Content-Type") or "audio/mpeg").split(";", 1)[0].strip()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:140]
        except Exception:
            pass
        raise RuntimeError(f"ElevenLabs HTTP {e.code}: {detail or e.reason}") from None
    if not audio:
        raise RuntimeError("ElevenLabs returned empty audio.")
    return audio, ctype or "audio/mpeg"
