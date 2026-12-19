"""Shared live voice synthesis for congregation phones (/listen).

Synthesizes each finished sermon line ONCE per active language and caches the audio clip in a
small in-memory ring buffer. Whether 1 person or 200 people are listening to Thai on church Wi-Fi,
the translator/TTS runs once per sentence.

Voice engine order for each line:
  1. ElevenLabs Flash v2.5 (when enabled + API key + voice ID configured + language supported)
  2. Offline neural voices (Kokoro, Piper Thai, Meta MMS Acholi/Luganda — free, zero internet)
  3. Phone browser speech fallback (sends `fallback: "speech"` so the phone's own TTS speaks it)

If ElevenLabs fails mid-sermon (Wi-Fi blip, quota), it automatically falls back to offline/browser
voice for that line without ever interrupting the service.
"""
from __future__ import annotations

import io
import json
import queue
import threading
import time
import urllib.parse
import urllib.request
import wave
from collections import OrderedDict

from . import elevenlabs_voice, mms_voice, neural_voice, piper_voice

MAX_CLIPS = 48        # audio clips kept in RAM across all languages (~1-3 MB total)
MAX_WAITING = 2       # per-language pending queue: drop oldest so phones stay live


def _pcm_to_wav(samples, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def _custom_tts_synth(text: str, cfg: dict, lang: str, speed: float = 1.0) -> tuple[bytes, str]:
    """OpenAI /v1/audio/speech-compatible custom TTS endpoint (e.g. Kokoro-FastAPI, MakHamTTS,
    VachanaTTS, Chatterbox, or OpenAI TTS)."""
    url = str(cfg.get("customTtsUrl") or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise RuntimeError("Custom TTS URL must start with http:// or https://")
    voice = str(cfg.get("customTtsVoice") or "af_heart").strip()
    model = str(cfg.get("customTtsModel") or "tts-1").strip()
    key = str(cfg.get("customTtsKey") or "").strip()
    body = json.dumps({
        "model": model,
        "input": text,
        "voice": voice,
        "speed": max(0.5, min(2.0, float(speed or 1.0))),
        "response_format": "mp3",
    }, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "RiahChurchTranslate"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        data = r.read()
        ctype = (r.headers.get("Content-Type") or "audio/mpeg").split(";", 1)[0].strip()
    if not data:
        raise RuntimeError("Custom TTS server returned empty audio.")
    return data, ctype


def _offline_synth(lang: str, text: str, voice_name: str | None = None, speed: float = 1.0) -> tuple[bytes, str] | None:
    """Try the installed offline neural voice for `lang`. Returns (wav_bytes, 'audio/wav') or None."""
    if voice_name and neural_voice.is_neural(voice_name) and neural_voice.installed() and lang in neural_voice.VOICES:
        data, rate = neural_voice.synthesize(text, voice_name, lang, speed=speed)
        return _pcm_to_wav(data, rate), "audio/wav"
    if piper_voice.installed(lang):
        data, rate = piper_voice.synthesize(text, voice_name, lang, speed=speed)
        return _pcm_to_wav(data, rate), "audio/wav"
    if neural_voice.installed() and lang in neural_voice.VOICES:
        data, rate = neural_voice.synthesize(text, voice_name, lang, speed=speed)
        return _pcm_to_wav(data, rate), "audio/wav"
    if mms_voice.installed(lang):
        data, rate = mms_voice.synthesize(text, voice_name, lang, speed=speed)
        return _pcm_to_wav(data, rate), "audio/wav"
    return None


class PhoneAudioHub:
    """Caches synthesized sermon audio clips and broadcasts `/api/audio/<id>/<lang>` events."""

    def __init__(self, hub, config_fn=None, listeners_fn=None):
        self.hub = hub
        self._config_fn = config_fn or (lambda: {})
        self._listeners_fn = listeners_fn or (lambda: {})
        self._lock = threading.Lock()
        self._clips: OrderedDict[tuple[int, str], tuple[bytes, str]] = OrderedDict()
        self._q: queue.Queue = queue.Queue()
        self._pending_by_lang: dict[str, int] = {}
        self._closed = False
        self.stats = {
            "provider": "offline",
            "chars": 0,
            "clips": 0,
            "fallbacks": 0,
            "lastError": "",
        }
        self._thread = threading.Thread(target=self._run, name="phone-audio", daemon=True)
        self._thread.start()

    def get(self, line_id: int, lang: str) -> tuple[bytes, str] | None:
        with self._lock:
            return self._clips.get((int(line_id), str(lang)))

    def clear(self):
        with self._lock:
            self._clips.clear()

    def reset_stats(self):
        with self._lock:
            self.stats.update(chars=0, clips=0, fallbacks=0, lastError="")

    def status(self) -> dict:
        with self._lock:
            return dict(self.stats)

    def on_event(self, ev: dict):
        """Hub tap: reacts only to finished translations when at least one phone wants voice."""
        if self._closed:
            return
        if ev.get("type") == "clear":
            self.clear()
            return
        if ev.get("type") != "translation":
            return
        line_id = ev.get("id")
        lang = ev.get("lang")
        text = (ev.get("dst") or "").strip()
        if line_id is None or not lang or not text:
            return
        counts = self._listeners_fn() or {}
        if counts.get(lang, 0) <= 0:
            return
        self.enqueue(int(line_id), str(lang), text)

    def enqueue(self, line_id: int, lang: str, text: str):
        with self._lock:
            if self._pending_by_lang.get(lang, 0) >= MAX_WAITING:
                # Drop-oldest behavior is handled in worker by skipping stale items if queue backed up.
                pass
            self._pending_by_lang[lang] = self._pending_by_lang.get(lang, 0) + 1
        self._q.put((line_id, lang, text, time.monotonic()))

    def close(self):
        self._closed = True
        try:
            self._q.put_nowait(None)
        except Exception:
            pass

    def _store(self, line_id: int, lang: str, audio: bytes, mime: str):
        with self._lock:
            self._clips[(line_id, lang)] = (audio, mime)
            self._clips.move_to_end((line_id, lang))
            while len(self._clips) > MAX_CLIPS:
                self._clips.popitem(last=False)

    def _run(self):
        while not self._closed:
            item = self._q.get()
            if item is None:
                return
            line_id, lang, text, queued_at = item
            with self._lock:
                rem = max(0, self._pending_by_lang.get(lang, 1) - 1)
                self._pending_by_lang[lang] = rem
            # If newer lines for the same language are already waiting, drop stale ones so phones stay live.
            if rem >= MAX_WAITING:
                continue
            try:
                self._produce(line_id, lang, text)
            except Exception as e:
                with self._lock:
                    self.stats["lastError"] = str(e)[:120]

    def _produce(self, line_id: int, lang: str, text: str):
        cfg = self._config_fn() or {}
        provider = str(cfg.get("provider") or "offline")
        speed = float(cfg.get("speed") or 1.0)
        stability = float(cfg.get("elevenLabsStability", 0.55))
        similarity = float(cfg.get("elevenLabsSimilarity", 0.78))
        el_key = elevenlabs_voice.resolve_key(cfg.get("elevenLabsKey"))
        el_voices = cfg.get("elevenLabsVoices") if isinstance(cfg.get("elevenLabsVoices"), dict) else {}
        el_voice_id = (el_voices.get(lang) or cfg.get("elevenLabsVoice") or "").strip()
        el_model = str(cfg.get("elevenLabsModel") or elevenlabs_voice.DEFAULT_MODEL)
        off_voices = cfg.get("offlineVoices") if isinstance(cfg.get("offlineVoices"), dict) else {}
        off_voice = off_voices.get(lang)

        audio, mime, used = None, "", "speech"
        if provider == "elevenlabs" and el_key and el_voice_id and elevenlabs_voice.supports(lang):
            try:
                audio, mime = elevenlabs_voice.synthesize(
                    text, el_voice_id, el_key, lang=lang, model_id=el_model, speed=speed,
                    stability=stability, similarity=similarity,
                )
                used = "elevenlabs"
                with self._lock:
                    self.stats["provider"] = "elevenlabs"
                    self.stats["chars"] += len(text)
                    self.stats["clips"] += 1
                    self.stats["lastError"] = ""
            except Exception as e:
                with self._lock:
                    self.stats["fallbacks"] += 1
                    self.stats["lastError"] = str(e)[:120]
        elif provider == "custom" and cfg.get("customTtsUrl"):
            try:
                audio, mime = _custom_tts_synth(text, cfg, lang, speed=speed)
                used = "custom"
                with self._lock:
                    self.stats["provider"] = "custom"
                    self.stats["clips"] += 1
                    self.stats["lastError"] = ""
            except Exception as e:
                with self._lock:
                    self.stats["fallbacks"] += 1
                    self.stats["lastError"] = str(e)[:120]

        if audio is None:
            try:
                got = _offline_synth(lang, text, voice_name=off_voice, speed=speed)
                if got is not None:
                    audio, mime = got
                    used = "offline"
                    with self._lock:
                        self.stats["clips"] += 1
                        if provider == "offline":
                            self.stats["provider"] = "offline"
            except Exception as e:
                with self._lock:
                    self.stats["lastError"] = str(e)[:120]

        if audio is not None:
            self._store(line_id, lang, audio, mime)
            self.hub.publish({
                "type": "audio",
                "id": line_id,
                "lang": lang,
                "url": f"/api/audio/{line_id}/{lang}",
                "mime": mime,
                "provider": used,
                "text": text,
            })
        else:
            # No server voice installed for this language: let the phone's own Web Speech voice read it.
            self.hub.publish({
                "type": "audio",
                "id": line_id,
                "lang": lang,
                "fallback": "speech",
                "provider": "speech",
                "text": text,
            })
