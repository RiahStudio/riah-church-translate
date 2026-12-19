"""Piper voices — the languages Kokoro does not speak, Thai first.

Captain, 2026-11-29: "I just want the churches to be able to have good voices and they said this one
sounded robotic" — and for a Thai church the robot is macOS's Kanya, the only Thai voice Apple ever
shipped and a compact one.

Piper is a small neural voice engine (VITS, ONNX, CPU, no internet, no account, MIT-licensed code)
with a real Thai model. Its Thai models need a grapheme-to-phoneme step, because Thai script has no
spaces and its vowels are written around the consonant: that step is TLTK, which produces IPA plus
tone digits. Both are free. Together they give a church a Thai voice that is not a robot, offline,
with no subscription and nothing leaving the room.

What this module needs beside the app:
    piper-tts, tltk, unicode-rbnf, numpy<2   (tltk is the fussy one: it needs numpy 1.x and it
    downloads its dictionary on first use, so a build for a church machine must pre-fetch that)

Where any of that is missing, `installed()` is False, the voice list has no Piper entry, and the app
keeps using the Mac's voice exactly as it does today. Shipping this cannot break an existing
install.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

PREFIX = "Piper: "

# app language -> (model file, spoken label, sample rate). English stays Kokoro's job.
MODELS = {
    "th": ("th_TH-tsync2-medium.onnx", "Thai", 22050),
    "es": ("es_MX-claude-high.onnx", "Spanish (Claude)", 22050),
    "fr": ("fr_FR-siwis-medium.onnx", "French (Siwis)", 22050),
    "pt": ("pt_BR-faber-medium.onnx", "Portuguese (Faber)", 22050),
    "de": ("de_DE-thorsten-high.onnx", "German (Thorsten)", 22050),
    "ru": ("ru_RU-dmitri-medium.onnx", "Russian (Dmitri)", 22050),
    "vi": ("vi_VN-vais1000-medium.onnx", "Vietnamese", 22050),
    "id": ("id_ID-news_tts-medium.onnx", "Indonesian", 22050),
    "ko": ("ko_KR-kss-medium.onnx", "Korean", 22050),
    "ja": ("ja_JP-hi_fi_captain-medium.onnx", "Japanese", 22050),
    "zh": ("zh_CN-huayan-medium.onnx", "Chinese (Huayan)", 22050),
    "hi": ("hi_IN-pratham-medium.onnx", "Hindi (Pratham)", 22050),
    "swh_Latn": ("sw_CD-lanfrica-medium.onnx", "Swahili", 22050),
    "arb_Arab": ("ar_JO-kareem-medium.onnx", "Arabic (Kareem)", 22050),
    "ukr_Cyrl": ("uk_UA-mykyta-high.onnx", "Ukrainian (Mykyta)", 22050),
    "pol_Latn": ("pl_PL-gosia-medium.onnx", "Polish (Gosia)", 22050),
    "nld_Latn": ("nl_BE-nathalie-medium.onnx", "Dutch (Nathalie)", 22050),
    "ita_Latn": ("it_IT-serena-high.onnx", "Italian (Serena)", 22050),
    "tur_Latn": ("tr_TR-dfki-medium.onnx", "Turkish", 22050),
    "npi_Deva": ("ne_NP-chitwan-medium.onnx", "Nepali", 22050),
}

_lock = threading.Lock()
_cache: dict = {}


def model_dir() -> Path:
    """Where the voice files live, beside the other neural models so one folder answers 'what does
    this app carry'."""
    env = os.environ.get("RIAH_PIPER_DIR")
    if env:
        return Path(env)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Riah Translate" / "neural" / "piper"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or home) / "Riah Translate" / "neural" / "piper"
    return home / ".riah" / "neural" / "piper"


def _engine_available() -> bool:
    try:
        import piper.voice  # noqa: F401
        return True
    except Exception:
        return False


def installed(lang: str = "th") -> bool:
    entry = MODELS.get(lang)
    if not entry or not _engine_available():
        return False
    d = model_dir()
    return (d / entry[0]).is_file() and (d / (entry[0] + ".json")).is_file()


def voices_for(lang: str) -> list[str]:
    """Voice names to offer for a language, in preference order. Empty when it is not installed."""
    if not installed(lang):
        return []
    return [PREFIX + MODELS[lang][1]]


def is_piper(voice: str | None) -> bool:
    return bool(voice) and voice.startswith(PREFIX)


def _load(lang: str):
    """Load the model once per language: a first line mid-service must not wait on a cold disk read
    twice, and a failed load is remembered rather than retried every sentence."""
    entry = MODELS.get(lang)
    if not entry:
        raise RuntimeError(f"no Piper voice for {lang}")
    key = lang
    with _lock:
        got = _cache.get(key)
        if isinstance(got, Exception):
            raise got
        if got is not None:
            return got
        if not installed(lang):
            raise RuntimeError("the Piper voice is not installed")
        d = model_dir()
        try:
            from piper.voice import PiperVoice
            voice = PiperVoice.load(str(d / entry[0]))
        except Exception as e:
            err = RuntimeError(f"the Piper voice could not load ({e})")
            _cache[key] = err
            raise err
        _cache[key] = voice
        return voice


def warm(lang: str = "th") -> bool:
    try:
        _load(lang)
        return True
    except Exception:
        return False


def synthesize(text: str, voice: str | None, lang: str, speed: float = 1.0):
    """(int16 mono samples, rate) for one line. Raises when the engine or model is missing so the
    caller can fall back to the Mac's voice instead of going silent."""
    import numpy as np

    engine = _load(lang)
    rate = MODELS[lang][2]
    # Piper's own API returns chunks; joining them keeps one sentence as one block of audio, which is
    # what the app's output stream expects.
    parts: list[bytes] = []
    for chunk in engine.synthesize(text):
        parts.append(chunk.audio_int16_bytes)
    if not parts:
        raise RuntimeError("the Piper voice produced no audio")
    data = np.frombuffer(b"".join(parts), dtype=np.int16)
    return data, rate
