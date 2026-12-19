"""Meta MMS voices: Acholi and Luganda, the Uganda languages no other offline engine speaks.

Captain, 2026-11-29: "Whatever you need to do that's free is fine with me I just want the churches
to be able to have good voices", and: "Are there any type downloadable voices that we can get
somewhere else on the web and load with this". Meta's MMS project trained a VITS voice for each of
these languages. They ship as PyTorch weights, which a church computer should not need, so the studio
exported each one to ONNX once (`tools/export-mms-voices.py`) and the app runs it on ONNX Runtime,
the same runtime Kokoro already uses. No internet, no account, CPU only.

MMS needs no phonemizer for these two languages: the text is lower-cased, every character the model
does not know is dropped, and a blank (id 0) goes between characters. That is the whole tokenizer, so
it lives here instead of pulling in `transformers`.

License: the MMS weights are CC-BY-NC-4.0, the same as the NLLB translator and the Sunbird pack:
fine for a church using the app free, not for selling it (see AGENT-RULES.md, "Licenses").

Where the engine or the files are missing, `installed()` is False, the voice list has no MMS entry,
and the app keeps the computer's own voice. Shipping this cannot break an existing install.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

PREFIX = "Natural: "

# app language -> (folder under model_dir(), spoken label)
MODELS = {
    "ach": ("mms-ach", "Acholi"),
    "lug_Latn": ("mms-lug", "Luganda"),
}
FILES = ("model.onnx", "vocab.json", "riah.json")

_lock = threading.Lock()
_cache: dict = {}


def model_dir() -> Path:
    env = os.environ.get("RIAH_MMS_DIR")
    if env:
        return Path(env)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Riah Translate" / "neural" / "mms"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or home) / "Riah Translate" / "neural" / "mms"
    return home / ".riah" / "neural" / "mms"


def _engine_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return True
    except Exception:
        return False


def installed(lang: str) -> bool:
    entry = MODELS.get(lang)
    if not entry or not _engine_available():
        return False
    d = model_dir() / entry[0]
    return all((d / f).is_file() for f in FILES)


def voices_for(lang: str) -> list[str]:
    if not installed(lang):
        return []
    return [PREFIX + MODELS[lang][1]]


def is_mms(voice: str | None) -> bool:
    return bool(voice) and voice.startswith(PREFIX)


def tokenize(text: str, vocab: dict) -> list[int]:
    """The MMS (VitsTokenizer) rule for languages without uroman or a phonemizer: lower-case, keep
    only characters the model knows, then a blank between every character and at both ends."""
    chars = [vocab[c] for c in text.lower() if c in vocab]
    out = [0] * (len(chars) * 2 + 1)
    out[1::2] = chars
    return out


def _load(lang: str):
    entry = MODELS.get(lang)
    if not entry:
        raise RuntimeError(f"no MMS voice for {lang}")
    with _lock:
        got = _cache.get(lang)
        if isinstance(got, Exception):
            raise got
        if got is not None:
            return got
        if not installed(lang):
            raise RuntimeError("the voice is not installed")
        d = model_dir() / entry[0]
        try:
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            sess = ort.InferenceSession(str(d / "model.onnx"), opts, providers=["CPUExecutionProvider"])
            vocab = json.loads((d / "vocab.json").read_text(encoding="utf-8"))
            rate = int(json.loads((d / "riah.json").read_text(encoding="utf-8"))["sampling_rate"])
        except Exception as e:
            err = RuntimeError(f"the voice could not load ({e})")
            _cache[lang] = err
            raise err
        got = (sess, vocab, rate)
        _cache[lang] = got
        return got


def warm(lang: str) -> bool:
    try:
        _load(lang)
        return True
    except Exception:
        return False


def synthesize(text: str, voice: str | None, lang: str, speed: float = 1.0):
    """(int16 mono samples, rate) for one line. Raises when the engine or model is missing, or the
    line has nothing the voice can say, so the caller can fall back instead of going silent."""
    import numpy as np

    sess, vocab, rate = _load(lang)
    ids = tokenize(text, vocab)
    if len(ids) < 3:
        raise RuntimeError("nothing in this line the voice can say")
    wav = sess.run(None, {"input_ids": np.asarray([ids], dtype=np.int64)})[0].reshape(-1)
    # The exported graph speaks at its trained pace. `speed` is accepted for the common signature but
    # not applied: a resample would raise the pitch along with the pace (a chipmunk preacher).
    peak = float(np.max(np.abs(wav))) if wav.size else 0.0
    if peak > 1.0:
        wav = wav / peak
    return (np.clip(wav, -1.0, 1.0) * 32767).astype(np.int16), rate
