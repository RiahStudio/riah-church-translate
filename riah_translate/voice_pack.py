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

from . import neural_voice, piper_voice

_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_PIPER_REV = "7d1912925c997866f80a3948d2122926c87a6058"
_PIPER = f"https://huggingface.co/rhasspy/piper-voices/resolve/{_PIPER_REV}/th/th_TH/tsync2/medium/"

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
}

CHUNK = 1 << 20
TIMEOUT = 30

_lock = threading.Lock()
_job: threading.Thread | None = None
_progress = {"state": "idle", "done": 0, "total": 0, "detail": ""}


class PackError(RuntimeError):
    pass


def _dir(pack: str) -> Path:
    return piper_voice.model_dir() if pack.startswith("piper") else neural_voice.model_dir()


def _engine(pack: str) -> bool:
    """Is the code that speaks this pack in this build? A pack without its engine is not offered."""
    try:
        if pack == "kokoro":
            import kokoro_onnx  # noqa: F401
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


def status() -> dict:
    """What the operator page shows: which packs this build can speak, which are on this computer,
    how much is left to fetch, and how a running download is going."""
    packs = {p: {"engine": _engine(p), "installed": _has(p)} for p in PACKS}
    wanted = [p for p, s in packs.items() if s["engine"] and not s["installed"]]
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


def start() -> dict:
    """Start the download in the background (the operator page polls `status`)."""
    global _job
    with _lock:
        if _job is not None and _job.is_alive():
            return {"ok": True, "already": True}
    wanted = [p for p in PACKS if _engine(p) and not _has(p)]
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
