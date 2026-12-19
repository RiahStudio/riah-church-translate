"""Curated catalog of top-rated free offline neural voices (Piper ONNX + Kokoro-82M), downloadable
one language at a time so churches never bloat their laptop with voices they don't need.

Every Piper file is pinned to rhasspy/piper-voices commit 7d1912925c997866f80a3948d2122926c87a6058
and verified by exact byte size and MD5 digest before being moved into place.
"""
from __future__ import annotations

import hashlib
import os
import threading
import urllib.request
from pathlib import Path

from . import neural_voice, piper_voice

PIPER_REV = "7d1912925c997866f80a3948d2122926c87a6058"
PIPER_BASE = f"https://huggingface.co/rhasspy/piper-voices/resolve/{PIPER_REV}/"
CHUNK = 1 << 20
TIMEOUT = 30

# lang -> {key, label, quality, files: [(filename, rel_path, size_bytes, md5)]}
PIPER_CATALOG: dict[str, dict] = {
    "th": {
        "key": "th_TH-tsync2-medium", "label": "Thai · Tsync2 (Medium)", "quality": "medium",
        "files": [
            ("th_TH-tsync2-medium.onnx", "th/th_TH/tsync2/medium/th_TH-tsync2-medium.onnx", 63221984, "374c795d4c3d7a87f26cdde51507a1e8"),
            ("th_TH-tsync2-medium.onnx.json", "th/th_TH/tsync2/medium/th_TH-tsync2-medium.onnx.json", 6013, "f3c228a0e18ef2296545f6041bac5377"),
        ],
    },
    "en": {
        "key": "en_US-lessac-high", "label": "English · Lessac (High)", "quality": "high",
        "files": [
            ("en_US-lessac-high.onnx", "en/en_US/lessac/high/en_US-lessac-high.onnx", 113895201, "99d1f6181a7f5ccbe3f117ba8ce63c93"),
            ("en_US-lessac-high.onnx.json", "en/en_US/lessac/high/en_US-lessac-high.onnx.json", 4883, "02e8e364c86b5d3b75e81704b0369856"),
        ],
    },
    "es": {
        "key": "es_MX-claude-high", "label": "Spanish · Claude (High)", "quality": "high",
        "files": [
            ("es_MX-claude-high.onnx", "es/es_MX/claude/high/es_MX-claude-high.onnx", 63122309, "cb1966e0ff20ca3aa010f6c9a0ce296a"),
            ("es_MX-claude-high.onnx.json", "es/es_MX/claude/high/es_MX-claude-high.onnx.json", 4963, "36882201922fabb409f18d284af3eddd"),
        ],
    },
    "fr": {
        "key": "fr_FR-siwis-medium", "label": "French · Siwis (Medium)", "quality": "medium",
        "files": [
            ("fr_FR-siwis-medium.onnx", "fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx", 63221984, "bb8456dcd54ce8143ee62c19bf2d4b41"),
            ("fr_FR-siwis-medium.onnx.json", "fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json", 6369, "9b6d1fac88510aa90c0cfc5a74e224fe"),
        ],
    },
    "pt": {
        "key": "pt_BR-faber-medium", "label": "Portuguese · Faber (Medium)", "quality": "medium",
        "files": [
            ("pt_BR-faber-medium.onnx", "pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx", 63221984, "9bf6f0670e3651512a786434bd0a6efe"),
            ("pt_BR-faber-medium.onnx.json", "pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx.json", 6257, "ab7990a354da6eca95f2f259f8f6464a"),
        ],
    },
    "de": {
        "key": "de_DE-thorsten-high", "label": "German · Thorsten (High)", "quality": "high",
        "files": [
            ("de_DE-thorsten-high.onnx", "de/de_DE/thorsten/high/de_DE-thorsten-high.onnx", 113895201, "256505fe58fb8b9d6ed78b83f6b8a9d2"),
            ("de_DE-thorsten-high.onnx.json", "de/de_DE/thorsten/high/de_DE-thorsten-high.onnx.json", 4875, "e81686e00a9d825e2488ead660bec6fd"),
        ],
    },
    "ru": {
        "key": "ru_RU-dmitri-medium", "label": "Russian · Dmitri (Medium)", "quality": "medium",
        "files": [
            ("ru_RU-dmitri-medium.onnx", "ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx", 63221984, "3f68914893fb107c454fd05e80196981"),
            ("ru_RU-dmitri-medium.onnx.json", "ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx.json", 6197, "7ba9b8c1470022d238b09c997bd46a9f"),
        ],
    },
    "vi": {
        "key": "vi_VN-vais1000-medium", "label": "Vietnamese · Vais1000 (Medium)", "quality": "medium",
        "files": [
            ("vi_VN-vais1000-medium.onnx", "vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx", 63221984, "8a5a85614964fd22ff77694a99048d12"),
            ("vi_VN-vais1000-medium.onnx.json", "vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx.json", 6197, "e134ef2bd72ef0a316de9b7285c52c93"),
        ],
    },
    "id": {
        "key": "id_ID-news_tts-medium", "label": "Indonesian · News (Medium)", "quality": "medium",
        "files": [
            ("id_ID-news_tts-medium.onnx", "id/id_ID/news_tts/medium/id_ID-news_tts-medium.onnx", 62950044, "17de01db7ac654655436b6e509893c72"),
            ("id_ID-news_tts-medium.onnx.json", "id/id_ID/news_tts/medium/id_ID-news_tts-medium.onnx.json", 5050, "c023cfa031cc9ed4cf5dd8d2ef1e48ed"),
        ],
    },
    "ko": {
        "key": "ko_KR-kss-medium", "label": "Korean · KSS (Medium)", "quality": "medium",
        "files": [
            ("ko_KR-kss-medium.onnx", "ko/ko_KR/kss/medium/ko_KR-kss-medium.onnx", 63221984, "5af4e532e1845ff15d856c2cb05f5c3d"),
            ("ko_KR-kss-medium.onnx.json", "ko/ko_KR/kss/medium/ko_KR-kss-medium.onnx.json", 6222, "4bf2dd167ed2f8b971da24a9c4cb2891"),
        ],
    },
    "ja": {
        "key": "ja_JP-hi_fi_captain-medium", "label": "Japanese · Hi-Fi Captain (Medium)", "quality": "medium",
        "files": [
            ("ja_JP-hi_fi_captain-medium.onnx", "ja/ja_JP/hi_fi_captain/medium/ja_JP-hi_fi_captain-medium.onnx", 76753841, "40d8742b895e8bfe685d8f343f028a35"),
            ("ja_JP-hi_fi_captain-medium.onnx.json", "ja/ja_JP/hi_fi_captain/medium/ja_JP-hi_fi_captain-medium.onnx.json", 6057, "4a2f63ebd34edf85a3a82f991c9d8efe"),
        ],
    },
    "zh": {
        "key": "zh_CN-huayan-medium", "label": "Chinese · Huayan (Medium)", "quality": "medium",
        "files": [
            ("zh_CN-huayan-medium.onnx", "zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx", 63201294, "40cdb7930ff91b81574d5f0489e076ea"),
            ("zh_CN-huayan-medium.onnx.json", "zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx.json", 4822, "1fda3ec1d0d3a5a74064397ea8fe0af0"),
        ],
    },
    "hi": {
        "key": "hi_IN-pratham-medium", "label": "Hindi · Pratham (Medium)", "quality": "medium",
        "files": [
            ("hi_IN-pratham-medium.onnx", "hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx", 63516050, "f1e5a629a9e533a7155910530109eb86"),
            ("hi_IN-pratham-medium.onnx.json", "hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx.json", 4970, "ab655cdad90f1939f00d1b3aaf440e99"),
        ],
    },
    "swh_Latn": {
        "key": "sw_CD-lanfrica-medium", "label": "Swahili · Lanfrica (Medium)", "quality": "medium",
        "files": [
            ("sw_CD-lanfrica-medium.onnx", "sw/sw_CD/lanfrica/medium/sw_CD-lanfrica-medium.onnx", 63221984, "3f8db3b5b896c3a95045043a5b3e5bca"),
            ("sw_CD-lanfrica-medium.onnx.json", "sw/sw_CD/lanfrica/medium/sw_CD-lanfrica-medium.onnx.json", 6135, "6ab3a1e1cdeb64c0c519633a6a4371d1"),
        ],
    },
    "arb_Arab": {
        "key": "ar_JO-kareem-medium", "label": "Arabic · Kareem (Medium)", "quality": "medium",
        "files": [
            ("ar_JO-kareem-medium.onnx", "ar/ar_JO/kareem/medium/ar_JO-kareem-medium.onnx", 63201294, "c0697df8a7fb180079cc5ac523f91a8e"),
            ("ar_JO-kareem-medium.onnx.json", "ar/ar_JO/kareem/medium/ar_JO-kareem-medium.onnx.json", 5024, "dd70b31eb5a395907241b1e5367ace3a"),
        ],
    },
    "ukr_Cyrl": {
        "key": "uk_UA-mykyta-high", "label": "Ukrainian · Mykyta (High)", "quality": "high",
        "files": [
            ("uk_UA-mykyta-high.onnx", "uk/uk_UA/mykyta/high/uk_UA-mykyta-high.onnx", 114204024, "a044d3c12c99ed7c4b687900b0545a6a"),
            ("uk_UA-mykyta-high.onnx.json", "uk/uk_UA/mykyta/high/uk_UA-mykyta-high.onnx.json", 4904, "4de596951b9faee6842ccc69a17b38a0"),
        ],
    },
    "pol_Latn": {
        "key": "pl_PL-gosia-medium", "label": "Polish · Gosia (Medium)", "quality": "medium",
        "files": [
            ("pl_PL-gosia-medium.onnx", "pl/pl_PL/gosia/medium/pl_PL-gosia-medium.onnx", 63221984, "5c52ba9b689945eb1b4efa7531d6cb49"),
            ("pl_PL-gosia-medium.onnx.json", "pl/pl_PL/gosia/medium/pl_PL-gosia-medium.onnx.json", 6131, "5fc8335375e53d5bee8bb99363a78fe0"),
        ],
    },
    "nld_Latn": {
        "key": "nl_BE-nathalie-medium", "label": "Dutch · Nathalie (Medium)", "quality": "medium",
        "files": [
            ("nl_BE-nathalie-medium.onnx", "nl/nl_BE/nathalie/medium/nl_BE-nathalie-medium.onnx", 63221984, "4d98134852e26058c04b7f2a57860420"),
            ("nl_BE-nathalie-medium.onnx.json", "nl/nl_BE/nathalie/medium/nl_BE-nathalie-medium.onnx.json", 6251, "531d96bc658b94b9546eba5771a7f3fd"),
        ],
    },
    "ita_Latn": {
        "key": "it_IT-serena-high", "label": "Italian · Serena (High)", "quality": "high",
        "files": [
            ("it_IT-serena-high.onnx", "it/it_IT/serena/high/it_IT-serena-high.onnx", 114204024, "0b4d9553883e439fd7bda5475e820bfe"),
            ("it_IT-serena-high.onnx.json", "it/it_IT/serena/high/it_IT-serena-high.onnx.json", 5252, "15ba3705d51c879d7290cb5bf9826d96"),
        ],
    },
    "tur_Latn": {
        "key": "tr_TR-dfki-medium", "label": "Turkish · DFKI (Medium)", "quality": "medium",
        "files": [
            ("tr_TR-dfki-medium.onnx", "tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx", 63201294, "f51287b350a042dd8d67b2b215145e5a"),
            ("tr_TR-dfki-medium.onnx.json", "tr/tr_TR/dfki/medium/tr_TR-dfki-medium.onnx.json", 4960, "683c97d5bf7588abb4d7b9ff556c9466"),
        ],
    },
    "npi_Deva": {
        "key": "ne_NP-chitwan-medium", "label": "Nepali · Chitwan (Medium)", "quality": "medium",
        "files": [
            ("ne_NP-chitwan-medium.onnx", "ne/ne_NP/chitwan/medium/ne_NP-chitwan-medium.onnx", 63221984, "be7be4a128aa3d0f12514dd31cd0742b"),
            ("ne_NP-chitwan-medium.onnx.json", "ne/ne_NP/chitwan/medium/ne_NP-chitwan-medium.onnx.json", 6224, "b9fb6655d52a3318b10d75b522af9167"),
        ],
    },
}

_lock = threading.Lock()
_busy: dict[str, dict] = {}


def catalog() -> list[dict]:
    """All top-rated free downloadable offline voices (Kokoro + 21 Piper languages)."""
    out = []
    # Kokoro-82M covers 8 languages with 20+ natural studio-grade voices in one ~354 MB pack.
    out.append({
        "id": "kokoro",
        "engine": "kokoro",
        "lang": "multi",
        "label": "Kokoro-82M · Top-rated natural voices (EN, ES, FR, PT, ZH, JA, HI, IT)",
        "sizeMB": 354,
        "installed": neural_voice.installed(),
        "voices": {k: neural_voice.all_voices_for(k) for k in neural_voice.VOICES},
    })
    for lang, info in PIPER_CATALOG.items():
        size = sum(f[2] for f in info["files"])
        d = piper_voice.model_dir()
        has = all((d / f[0]).is_file() and (d / f[0]).stat().st_size == f[2] for f in info["files"])
        out.append({
            "id": f"piper-{lang}",
            "engine": "piper",
            "lang": lang,
            "label": info["label"],
            "quality": info["quality"],
            "sizeMB": round(size / 1e6),
            "installed": has,
        })
    return out


def _md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def download_piper(lang: str, *, opener=urllib.request.urlopen, progress=None) -> Path:
    """Download one Piper language voice with exact size + MD5 verification."""
    info = PIPER_CATALOG.get(lang)
    if not info:
        raise ValueError(f"No free Piper voice listed for '{lang}'.")
    dest = piper_voice.model_dir()
    dest.mkdir(parents=True, exist_ok=True)
    total = sum(f[2] for f in info["files"])
    done = 0
    for name, rel, size, md5_want in info["files"]:
        final = dest / name
        if final.is_file() and final.stat().st_size == size:
            done += size
            if progress:
                progress(done, total)
            continue
        part = dest / (name + ".part")
        have = part.stat().st_size if part.is_file() else 0
        if have > size:
            part.unlink()
            have = 0
        if have < size:
            req = urllib.request.Request(PIPER_BASE + rel, headers={"User-Agent": "RiahChurchTranslate"})
            if have:
                req.add_header("Range", f"bytes={have}-")
            with opener(req, timeout=TIMEOUT) as r:
                if have and getattr(r, "status", 206) != 206:
                    have = 0
                done += have
                if progress:
                    progress(done, total)
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        blk = r.read(CHUNK)
                        if not blk:
                            break
                        f.write(blk)
                        done += len(blk)
                        if progress:
                            progress(min(done, total), total)
        else:
            done += size
        if part.stat().st_size != size or _md5(part) != md5_want:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"{name} did not download cleanly (checksum mismatch).")
        os.replace(part, final)
    piper_voice._cache.pop(lang, None)
    return dest


def start_download(lang: str, on_progress=None) -> dict:
    """Kick off a background download for one language's free Piper voice (or 'kokoro')."""
    if lang == "kokoro":
        from . import voice_pack
        return voice_pack.start(["en"])
    if lang not in PIPER_CATALOG:
        return {"ok": False, "error": f"No downloadable free voice for {lang}."}
    with _lock:
        st = _busy.get(lang)
        if st and st.get("state") == "downloading":
            return {"ok": True, "already": True}
        _busy[lang] = {"state": "downloading", "done": 0, "total": sum(f[2] for f in PIPER_CATALOG[lang]["files"])}

    def run():
        try:
            def prog(done, total):
                with _lock:
                    _busy[lang] = {"state": "downloading", "done": done, "total": total}
                if on_progress:
                    on_progress(lang, "downloading", done, total)
            download_piper(lang, progress=prog)
            with _lock:
                _busy[lang] = {"state": "installed", "done": 1, "total": 1}
            if on_progress:
                on_progress(lang, "installed", 1, 1)
        except Exception as e:
            with _lock:
                _busy[lang] = {"state": "failed", "error": str(e)[:120]}
            if on_progress:
                on_progress(lang, "failed", 0, 0)

    threading.Thread(target=run, name=f"free-voice-{lang}", daemon=True).start()
    return {"ok": True, "lang": lang}


def downloads_state() -> dict:
    with _lock:
        return {k: dict(v) for k, v in _busy.items()}
