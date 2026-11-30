"""Downloadable language packs: every language choosable, nothing bloating the machine.

Captain, 2026-11-29: "all languages should be choosable and downloadable… some people will be using it
for Thai, some for Acholi… I don't want it clocking up people's systems with languages they don't need."

That is exactly the shape of this module. The base model already carries 202 languages; a church that
speaks Thai never downloads anything else. A church that needs Acholi downloads ONE pack, on the day it
picks Acholi, with a progress bar — and that pack covers the whole Uganda family it belongs to, because
splitting one multilingual model eight ways would cost eight times the disk for the same words.

What is in the registry today:

  sunbird-ug   Translation for the eight Uganda languages NLLB was never taught — Acholi, Ateso,
               Lusoga, Runyankole, Rutooro, Ma'di, Lango and Lugbara — from Sunbird AI's 76-language
               model (CC-BY-NC 4.0, ungated, so any church can fetch it without an account).
               Verified end to end on this box: Matthew 11:28 and Psalm 23:1 in Acholi, Ateso and
               Lusoga, with Thai still served by the base model in the same call.

The pack lives on a public release in its own repo (riah-translate-packs): the app's own repo is private,
# and a private repo's release links answer 404 to every church computer, which is exactly what happened
# the first time this shipped. The pack repo stays public, resumable, no account needed; the app code
# stays private. The pack's sha256 is checked before the
install is trusted, and the folder it lands in is the app's own data folder, so an app update never
deletes a church's pack and a pack never touches the app itself.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

# One pack can cover many languages, because the model under it is multilingual. A church
# downloads one file the day it first picks any language from the list.
REGISTRY: dict[str, dict] = {
    "sunbird-ug": {
        "name": "Uganda languages",
        "what": "Acholi, Ateso, Lusoga, Runyankole, Rutooro, Ma'di",
        "size_mb": 1450,
        "url": "https://github.com/RiahStudio/riah-translate-packs/releases/download/packs/sunbird-ug-ct2-int8.zip",
        "sha256": "7bd54f33623a3d062b0cb7a065d43604fffb28efd60156099e55f166ac705e27",
        "license": "CC-BY-NC 4.0 · Sunbird AI · attribution kept inside the pack",
        # our language code -> the code inside the pack's tokenizer
        "languages": {
            "ach": "ach", "teo": "teo", "xog": "xog", "nyn": "nyn",
            "ttj": "ttj", "myx": "myx", "laj": "laj", "lgg": "lgg",
        },
    },
}


def pack_dir() -> Path:
    """Where packs live: beside the neural models, in the app's own data folder."""
    from . import neural_voice
    return neural_voice.model_dir().parent / "packs"


def installed(pack_id: str) -> bool:
    """A pack counts as installed when its model folder has the files the translator loads."""
    p = REGISTRY.get(pack_id) or {}
    return bool(p) and (pack_dir() / pack_id / "model.bin").exists()


def list_packs() -> list[dict]:
    """[{id, name, what, size_mb, license, installed}] for the picker and the settings page."""
    return [dict(id=k, name=v["name"], what=v["what"], size_mb=v["size_mb"],
                 license=v["license"], installed=installed(k))
            for k, v in REGISTRY.items()]


def _sha256(path: Path, progress=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            if progress:
                progress(f.tell())
    return h.hexdigest()


def download_pack(pack_id: str, progress=None, verify: bool = True) -> Path:
    """Fetch the pack to the app's data folder and unpack it. `progress(done_bytes, total_bytes)`
    lets the panel show a real bar; on failure nothing half-installed is left behind."""
    p = REGISTRY[pack_id]
    dest = pack_dir() / pack_id
    if dest.exists():
        shutil.rmtree(dest)
    with tempfile.TemporaryDirectory() as tmp:
        url = p["url"]
        req = urllib.request.Request(url, headers={"User-Agent": "RiahTranslate"})
        total = int(urllib.request.urlopen(req, timeout=60).headers.get("Content-Length") or 0)
        blob = Path(tmp) / "pack.zip"
        with urllib.request.urlopen(req, timeout=60) as r, open(blob, "wb") as f:
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total or p["size_mb"] * 1_048_576)
        if verify and p["sha256"]:
            got = _sha256(blob)
            if got != p["sha256"]:
                raise ValueError("The pack did not arrive intact (checksum mismatch). Nothing was installed.")
        import zipfile
        with zipfile.ZipFile(blob) as z:
            z.extractall(dest)
    if not (dest / "model.bin").exists():
        shutil.rmtree(dest, ignore_errors=True)
        raise ValueError("The pack arrived but had no model inside. Nothing was installed.")
    return dest


def remove_pack(pack_id: str) -> bool:
    """A church that no longer needs a pack can delete it; the languages simply become 'download' again."""
    dest = pack_dir() / pack_id
    if dest.exists():
        shutil.rmtree(dest)
        return True
    return False


def pack_for(lang_code: str) -> str | None:
    """The pack id serving this language, when that pack is installed. None = the base model."""
    for pack_id, p in REGISTRY.items():
        if lang_code in p["languages"] and installed(pack_id):
            return pack_id
    return None


def code_for(lang_code: str) -> str | None:
    """The language's code inside the pack's own tokenizer (Acholi is 'ach', not 'ach_Latn')."""
    for p in REGISTRY.values():
        if lang_code in p["languages"]:
            return p["languages"][lang_code]
    return None


def source_code(pack_id: str) -> str:
    """How the pack spells the language being translated FROM (Sunbird uses 'eng', NLLB 'eng_Latn')."""
    return REGISTRY[pack_id].get("source_code", "eng")


def status_for(lang_code: str) -> dict:
    """What the picker shows next to a language: ready / download / licence / not in this pack."""
    from .langs import LANGS
    info = LANGS.get(lang_code, {})
    pid = info.get("pack")
    if not pid:
        return dict(state="ready")
    p = REGISTRY.get(pid)
    if not p:
        return dict(state="unknown-pack", note="The pack for this language has not been published.")
    if lang_code in p.get("missing", {}):
        return dict(state="licence", note=p["missing"][lang_code], pack=pid)
    if installed(pid):
        return dict(state="ready", pack=pid)
    return dict(state="download", pack=pid, size_mb=p["size_mb"], what=p["what"])
