"""Neural voices — a real voice instead of the Mac's compact one.

Captain, 2026-11-29: "still too robotic."

The Mac's built-in voices come in two kinds: the compact ones every Mac has (they sound like a
1980s answering machine) and the Premium/Enhanced ones a user has to download by hand in System
Settings. When none of the premium ones is installed, the app speaks with a compact voice and there
is nothing in the code that can fix that — it is the voice, not the plumbing.

So the app can carry its own voice. This module drives Kokoro (82M parameters, ONNX, CPU, no
internet) for the languages it covers: English, Spanish, French, Hindi, Italian, Portuguese,
Japanese and Mandarin. It is far more natural than a compact Mac voice and it needs no Apple
download, no account and no cloud — the model lives in the app's data folder and the audio never
leaves the machine.

What it does NOT cover: Thai, Khmer, Burmese, Korean, Vietnamese, Indonesian, Tagalog and Lao. For
those the app keeps using the Mac's voice (and says so), because a bad voice in the right language
beats a beautiful voice in the wrong one.

The model is a one-time download (~350 MB). Until it is there, `installed()` is False, the voice
list simply has no neural entries, and everything falls back to `say` exactly as before — nothing
breaks by shipping this, and nothing changes for a church that never downloads it.
"""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

# Kokoro's own language codes, not ours.
KOKORO_LANG = {
    "en": "en-us", "es": "es", "fr": "fr-fr", "hi": "hi", "it": "it",
    "pt": "pt-br", "ja": "ja", "zh": "cmn",
}

# Two voices per language, a woman and a man, chosen for a spoken sermon rather than for a
# commercial: the flattest and the most cartoonish of Kokoro's voices are deliberately left out.
VOICES = {
    # Michael first: Captain chose him for a sermon on 2026-11-29, from three samples read aloud.
    # Order here is the default, because pick_voice() takes the head of the list.
    "en": [("am_michael", "Michael"), ("af_heart", "Heart")],
    "es": [("ef_dora", "Dora"), ("em_alex", "Alex")],
    "fr": [("ff_siwis", "Siwis")],
    "hi": [("hf_alpha", "Alpha"), ("hm_omega", "Omega")],
    "it": [("if_sara", "Sara"), ("im_nicola", "Nicola")],
    "pt": [("pf_dora", "Dora"), ("pm_alex", "Alex")],
    "ja": [("jf_alpha", "Alpha"), ("jm_kumo", "Kumo")],
    "zh": [("zf_xiaobei", "Xiaobei"), ("zm_yunjian", "Yunjian")],
}

PREFIX = "Neural: "          # how a neural voice appears in the app's voice list
MODEL = "kokoro-v1.0.onnx"
VOICE_BIN = "voices-v1.0.bin"

_lock = threading.Lock()
_engine = None


def model_dir() -> Path:
    """Where the two model files live: the app's own data folder, so an update never deletes them."""
    env = os.environ.get("RIAH_NEURAL_DIR")
    if env:
        return Path(env)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Riah Translate" / "neural"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or home) / "Riah Translate" / "neural"
    return home / ".riah" / "neural"


def installed() -> bool:
    d = model_dir()
    return (d / MODEL).is_file() and (d / VOICE_BIN).is_file()


def voices_for(lang: str) -> list[str]:
    """The neural voice names to offer for a language, in preference order: Kokoro where it speaks
    the language, then Piper for Thai (which Kokoro does not). Empty means this machine has no neural
    voice for it and the Mac's own voice stays in charge."""
    from . import mms_voice, piper_voice

    if installed() and lang in VOICES:
        return [PREFIX + label for _id, label in VOICES[lang]]
    return piper_voice.voices_for(lang) or mms_voice.voices_for(lang)


def is_neural(voice: str | None) -> bool:
    return bool(voice) and voice.startswith(PREFIX)


# Additional top-rated voices already baked into Kokoro's voices-v1.0.bin (zero extra download),
# offered in Phone Live Voice so churches can pick the voice that fits their room best.
EXTRA_VOICES = {
    "en": [("af_bella", "Bella"), ("af_nicole", "Nicole"), ("af_sarah", "Sarah"),
           ("am_adam", "Adam"), ("am_fenrir", "Fenrir"), ("bm_george", "George (UK)"),
           ("bf_emma", "Emma (UK)")],
    "zh": [("zf_xiaoxiao", "Xiaoxiao"), ("zm_yunxi", "Yunxi"), ("zm_yunyang", "Yunyang")],
    "ja": [("jf_gongitsune", "Gongitsune"), ("jf_nezumi", "Nezumi")],
    "hi": [("hf_beta", "Beta"), ("hm_psi", "Psi")],
}


def all_voices_for(lang: str) -> list[str]:
    """Every Kokoro voice for `lang` (default pair first, then top-rated extras)."""
    pairs = list(VOICES.get(lang) or ()) + list(EXTRA_VOICES.get(lang) or ())
    return [PREFIX + label for _id, label in pairs]


def _id_for(voice: str | None, lang: str) -> str:
    """'Neural: Heart' -> 'af_heart'. An unknown label falls back to the first voice of the language,
    so an old saved setting never leaves a language silent."""
    pairs = list(VOICES.get(lang) or ()) + list(EXTRA_VOICES.get(lang) or ())
    if not pairs:
        raise RuntimeError(f"no neural voice for {lang}")
    label = (voice or "")[len(PREFIX):] if is_neural(voice) else ""
    for vid, lbl in pairs:
        if lbl == label:
            return vid
    return pairs[0][0]


def _load():
    """Load Kokoro once. Import errors are the normal 'not installed' path on a machine that never
    downloaded it, so they are reported as unavailable rather than raised at import time."""
    global _engine
    with _lock:
        if _engine is not None:
            return _engine
        if not installed():
            raise RuntimeError("neural voices are not installed")
        try:
            from kokoro_onnx import Kokoro
        except Exception as e:                                  # pragma: no cover - optional dep
            raise RuntimeError(f"the neural voice engine is missing ({e})")
        d = model_dir()
        try:
            _engine = Kokoro(str(d / MODEL), str(d / VOICE_BIN))
        except Exception as e:
            # a half-downloaded or corrupt model is a fallback case, not a crash: the caller speaks
            # with the Mac's voice instead of the language going silent mid-service
            raise RuntimeError(f"the neural voice engine could not load its model ({e})")
        return _engine


def warm() -> bool:
    """Load the model ahead of time (a service should never wait on a first load)."""
    try:
        _load()
        return True
    except Exception:
        return False


def synthesize(text: str, voice: str | None, lang: str, speed: float = 1.0):
    """(int16 mono samples, rate) for one line. Raises when the engine is missing, so the caller can
    fall back to `say` instead of going silent."""
    import numpy as np

    engine = _load()
    vid = _id_for(voice, lang)
    samples, rate = engine.create(text, voice=vid, speed=max(0.6, min(1.6, speed or 1.0)),
                                  lang=KOKORO_LANG.get(lang, "en-us"))
    audio = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (audio * 32767.0).astype(np.int16), int(rate)
