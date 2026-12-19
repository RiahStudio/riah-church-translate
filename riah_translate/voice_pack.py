"""The natural-voice pack: one button, one download, then the app speaks without a robot.

Captain, 2026-11-29: "I just want the churches to be able to have good voices."

The neural voices (Kokoro for eight languages, Piper for Thai) ship as code in the app, but their
model files are too big to put inside the installer. This module fetches them once into the app's
own data folder, the same folder `neural_voice` and `piper_voice` already look in:

    Kokoro  kokoro-v1.0.onnx + voices-v1.0.bin      ~337 MB   (GitHub release model-files-v1.0)
    Piper   th_TH-tsync2-medium.onnx + .onnx.json   ~63 MB    (rhasspy/piper-voices, pinned commit)

Every file is pinned to a fixed address and checked against its size and SHA-256, so a changed page
can never change what a church gets. A download cut off halfway carries on from where it stopped
(a `.part` file beside the real one) and only a file that passes its check is moved into place, so
the voice list never offers a half-downloaded voice.

Nothing here runs unless the operator presses the button. A church that never presses it keeps the
computer's own voices, exactly as before.
"""
from __future__ import annotations

import hashlib
import os
import threading
import urllib.request
from pathlib import Path

from . import mms_voice, neural_voice, piper_voice

_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_PIPER_REV = "7d1912925c997866f80a3948d2122926c87a6058"
_PIPER = f"https://huggingface.co/rhasspy/piper-voices/resolve/{_PIPER_REV}/th/th_TH/tsync2/medium/"
# Meta MMS voices exported to ONNX by tools/export-mms-voices.py, hosted beside the Uganda language
# pack on the public packs release (this repo is private, so its own release links 404 for churches).
_MMS = "https://github.com/RiahStudio/riah-translate-packs/releases/download/packs/"

# pack -> [(file name, url, size in bytes, sha256)]
PACKS = {
    "kokoro": [
        (neural_voice.MODEL, _KOKORO + neural_voice.MODEL, 325532387,
         "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
        (neural_voice.VOICE_BIN, _KOKORO + neural_voice.VOICE_BIN, 28214398,
         "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    ],
    "piper-th": [
        ("th_TH-tsync2-medium.onnx", _PIPER + "th_TH-tsync2-medium.onnx", 63221984,
         "9ffac13ddf0996c0016e0447c40017562221fd8ecd6f2a7682100d7b43d5aede"),
        ("th_TH-tsync2-medium.onnx.json", _PIPER + "th_TH-tsync2-medium.onnx.json", 6013,
         "e0585782a8e6aa10d4ef290a8f41baf4b047feb0ff2dfda602773823142350d4"),
    ],
    "mms-ach": [
        ("model.onnx", _MMS + "mms-ach-model.onnx", 114200381,
         "e99b2254b42002e2c0ef8fe54c5685c25394628ca3a6cef0fc5124ee07591057"),
        ("vocab.json", _MMS + "mms-ach-vocab.json", 302,
         "93696265de02616ce7d9d292088e9b6dfc64cc51ac63cde5f23390a9cbd04396"),
        ("riah.json", _MMS + "mms-ach-riah.json", 170,
         "55a3b0a51a8ea78d6132b8a6f70990c26161d6da034ba29a403f26cadaf7fe0d"),
    ],
    "mms-lug": [
        ("model.onnx", _MMS + "mms-lug-model.onnx", 114201917,
         "5b13001ef49c629b81781c861c0c70be0a6aa3a27aa9b0192b1a42f28fdc113b"),
        ("vocab.json", _MMS + "mms-lug-vocab.json", 324,
         "9055e1b2409457f2d9ad4fb23c2d9d88a2b9f190ba3784ee49b03d34867d6519"),
        ("riah.json", _MMS + "mms-lug-riah.json", 170,
         "dcf599fcc95916287921e3ad2e1d3f7cf24d518d1c9b18bf1eef63eb4e2d3127"),
    ],
}

# Packs that only one language needs: fetched only when the church translates into that language,
# so a Thai church never downloads 230 MB of Uganda voices. Packs not listed here go to everyone.
PACK_LANG = {"mms-ach": "ach", "mms-lug": "lug_Latn"}

CHUNK = 1 << 20
TIMEOUT = 30

_lock = threading.Lock()
_job: threading.Thread | None = None
_progress = {"state": "idle", "done": 0, "total": 0, "detail": ""}


class PackError(RuntimeError):
    pass


def _dir(pack: str) -> Path:
    if pack.startswith("mms-"):
        return mms_voice.model_dir() / pack
    return piper_voice.model_dir() if pack.startswith("piper") else neural_voice.model_dir()


def _wanted_here(pack: str, langs=None) -> bool:
    """A language-specific pack is wanted only where that language is one of the church's targets."""
    lang = PACK_LANG.get(pack)
    return lang is None or (langs is not None and lang in langs)


def _engine(pack: str) -> bool:
    """Is the code that speaks this pack in this build? A pack without its engine is not offered."""
    try:
        if pack == "kokoro":
            import kokoro_onnx  # noqa: F401
        elif pack.startswith("mms-"):
            import onnxruntime  # noqa: F401
        else:
            import piper.voice  # noqa: F401
        return True
    except Exception:
        return False


def _has(pack: str) -> bool:
    d = _dir(pack)
    return all((d / name).is_file() and (d / name).stat().st_size == size for name, _u, size, _s in PACKS[pack])


def missing_bytes(packs=None) -> int:
    total = 0
    for p in packs or PACKS:
        d = _dir(p)
        for name, _u, size, _s in PACKS[p]:
            f = d / name
            if not (f.is_file() and f.stat().st_size == size):
                total += size
    return total


def status(langs=None) -> dict:
    """What the operator page shows: which packs this build can speak, which are on this computer,
    how much is left to fetch, and how a running download is going."""
    packs = {p: {"engine": _engine(p), "installed": _has(p)} for p in PACKS}
    wanted = [p for p, s in packs.items() if s["engine"] and not s["installed"] and _wanted_here(p, langs)]
    with _lock:
        prog = dict(_progress)
    return {"packs": packs, "offer": bool(wanted), "missingMB": round(missing_bytes(wanted) / 1e6),
            "progress": prog}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(name: str, url: str, size: int, sha: str, dest: Path, on_bytes, opener=urllib.request.urlopen):
    """One file, resumed from its .part, checked, then moved into place."""
    final = dest / name
    if final.is_file() and final.stat().st_size == size:
        on_bytes(size)
        return
    dest.mkdir(parents=True, exist_ok=True)
    part = dest / (name + ".part")
    have = part.stat().st_size if part.is_file() else 0
    if have > size:
        part.unlink()
        have = 0
    if have < size:
        req = urllib.request.Request(url, headers={"User-Agent": "RiahChurchTranslate"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        with opener(req, timeout=TIMEOUT) as r:
            if have and getattr(r, "status", 206) != 206:   # the server ignored the resume: start over
                have = 0
            on_bytes(have)
            with open(part, "ab" if have else "wb") as f:
                while True:
                    block = r.read(CHUNK)
                    if not block:
                        break
                    f.write(block)
                    on_bytes(len(block))
    else:
        on_bytes(size)
    if part.stat().st_size != size or _sha256(part) != sha:
        part.unlink(missing_ok=True)
        raise PackError(f"{name} did not download cleanly")
    os.replace(part, final)


def _prefetch_tltk():
    """TLTK fetches its Thai dictionary the first time it is used. Do that now, while the internet is
    on, so the first Thai line in a service never waits on (or fails for) a download."""
    try:
        piper_voice.synthesize("สวัสดี", None, "th")   # one word: loads the model and the dictionary
    except Exception:
        pass


def download(packs=None, opener=urllib.request.urlopen) -> None:
    """Fetch every missing file of the packs this build can speak. Raises PackError on failure;
    what already arrived stays, so pressing the button again carries on."""
    packs = [p for p in (packs or PACKS) if p in PACKS]
    total = missing_bytes(packs)
    seen = [0]

    def on_bytes(n):
        seen[0] += n
        with _lock:
            _progress.update(done=min(seen[0], total) if total else 0)

    with _lock:
        _progress.update(state="downloading", done=0, total=total,
                         detail=f"Getting the natural voices (about {round(total / 1e6)} MB, once).")
    try:
        for p in packs:
            for name, url, size, sha in PACKS[p]:
                if (_dir(p) / name).is_file() and (_dir(p) / name).stat().st_size == size:
                    continue
                _fetch(name, url, size, sha, _dir(p), on_bytes, opener=opener)
            if p.startswith("piper"):
                _prefetch_tltk()
    except PackError:
        raise
    except Exception as e:
        raise PackError("the download stopped (check the internet, then press the button again; "
                        "it carries on from where it stopped)") from e


def start(langs=None) -> dict:
    """Start the download in the background (the operator page polls `status`)."""
    global _job
    with _lock:
        if _job is not None and _job.is_alive():
            return {"ok": True, "already": True}
    wanted = [p for p in PACKS if _engine(p) and not _has(p) and _wanted_here(p, langs)]
    if not wanted:
        return {"ok": True, "nothing": True}

    def run():
        try:
            download(wanted)
            with _lock:
                _progress.update(state="done", detail="The natural voices are ready. Pick one in the voice list.")
        except Exception as e:
            with _lock:
                _progress.update(state="failed", detail=f"Couldn't get the voices: {e}.")

    _job = threading.Thread(target=run, name="voice-pack", daemon=True)
    _job.start()
    return {"ok": True}
