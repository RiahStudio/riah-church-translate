"""Translation backends.

* NllbTranslator (default): Meta's NLLB-200 distilled 1.3B, in the int8 CTranslate2 build published
  by OpenNMT (the CTranslate2 authors). Offline, free, ~1.4 GB, one model for 200 languages.
  Licence: CC-BY-NC-4.0, so fine for a church service, not for selling.
* LlmTranslator (optional): any local Ollama model (e.g. qwen3:8b). Slower, but it reads the last
  few lines for context and follows the glossary and church vocabulary, so it usually reads better.
* EchoTranslator: shows the original in both columns. Used when nothing else is available, so a
  broken translator is visible on screen instead of a blank column.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request

from .bible_words import bible_fix, bible_words
from .langs import lang

# The full model reads better; the half-size one is what an old laptop can actually keep up with.
# Measured on a Linux test machine (1 thread, int8): 1.3B is about twice the time per line of 600M,
# and 600M still produced correct Thai and Luganda ("จงมาหาข้าพเจ้า…", "Mujje gye ndi mmwe…") for
# Matthew 11:28. On a 2012 dual-core that is the difference between a queue that grows and one that
# keeps up, so the machine's memory picks the model, not a setting an operator has to find.
NLLB_REPO = "OpenNMT/nllb-200-distilled-1.3B-ct2-int8"
NLLB_REPO_LITE = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
LITE_BELOW_GB = 8.0          # below this much RAM the app takes the 600M model


def total_ram_gb() -> float:
    """Installed memory, or 0 when it cannot be read (then the full model is used)."""
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX(); st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return st.ullTotalPhys / 1e9
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except Exception:
        return 0.0


def choose_nllb_repo(ram_gb: float | None = None, override: str | None = None, lane: str | None = None) -> str:
    """Which translation model this computer gets. `override` is the operator's explicit choice
    ("full" or "lite"); otherwise small machines take the 600M model so a service is not a queue."""
    if override:
        o = override.strip().lower()
        if o in ("lite", "small", "600m", "600"):
            return NLLB_REPO_LITE
        if o in ("full", "1.3b", "big"):
            return NLLB_REPO
    # a slow lane gets the small model even on a machine that has the memory for the big one: on
    # those machines the processor, not the RAM, is what a service runs out of
    if lane in ("light", "block", "text"):
        return NLLB_REPO_LITE
    if ram_gb is None:
        ram_gb = total_ram_gb()
    return NLLB_REPO_LITE if 0 < ram_gb < LITE_BELOW_GB else NLLB_REPO


_THAI = "฀-๿"


_CJK = "㐀-鿿豈-﫿"
_FULL = {",": "，", ".": "。", "!": "！", "?": "？", ":": "：", ";": "；"}



# Scripts a model sometimes leaks into the wrong language: NLLB produced "เพราะพวกเขาจะ तृप्त" for Thai
# (Devanagari inside a Thai line) on the held-out verses. A church sees that on a projector as broken
# text, so characters from a script the target does not use are dropped before anything else runs.
_BLOCKS = {
    "devanagari": (0x0900, 0x097F), "bengali": (0x0980, 0x09FF), "gurmukhi": (0x0A00, 0x0A7F),
    "gujarati": (0x0A80, 0x0AFF), "oriya": (0x0B00, 0x0B7F), "tamil": (0x0B80, 0x0BFF),
    "telugu": (0x0C00, 0x0C7F), "kannada": (0x0C80, 0x0CFF), "malayalam": (0x0D00, 0x0D7F),
    "sinhala": (0x0D80, 0x0DFF), "thai": (0x0E00, 0x0E7F), "lao": (0x0E80, 0x0EFF),
    "tibetan": (0x0F00, 0x0FFF), "myanmar": (0x1000, 0x109F), "georgian": (0x10A0, 0x10FF),
    "ethiopic": (0x1200, 0x137F), "cherokee": (0x13A0, 0x13FF), "khmer": (0x1780, 0x17FF),
    "mongolian": (0x1800, 0x18AF), "arabic": (0x0600, 0x06FF), "syriac": (0x0700, 0x074F),
    "hebrew": (0x0590, 0x05FF), "armenian": (0x0530, 0x058F), "cyrillic": (0x0400, 0x04FF),
    "greek": (0x0370, 0x03FF), "hangul": (0xAC00, 0xD7AF), "kana": (0x3040, 0x30FF),
    "cjk": (0x4E00, 0x9FFF),
}

# The script each language is written in (plus the ones it legitimately mixes).
OWN_SCRIPT = {
    "th": {"thai"}, "lo": {"lao"}, "my": {"myanmar"}, "km": {"khmer"}, "shn": {"myanmar"},
    "hi": {"devanagari"}, "bn": {"bengali"}, "ta": {"tamil"}, "te": {"telugu"}, "ml": {"malayalam"},
    "si": {"sinhala"}, "ar": {"arabic"}, "fa": {"arabic"}, "he": {"hebrew"}, "el": {"greek"},
    "ru": {"cyrillic"}, "uk": {"cyrillic"}, "bg": {"cyrillic"}, "sr": {"cyrillic"},
    "ko": {"hangul"}, "ja": {"cjk", "kana"}, "zh": {"cjk"}, "zh-TW": {"cjk"},
    "am": {"ethiopic"}, "ka": {"georgian"}, "mn": {"cyrillic"},
}

# ISO-15924 script tag -> allowed non-Latin Unicode blocks, so all 202+ NLLB languages reject foreign script leaks.
_NLLB_SCRIPT = {
    "Arab": {"arabic"}, "Armn": {"armenian"}, "Beng": {"bengali"}, "Cyrl": {"cyrillic"},
    "Deva": {"devanagari"}, "Ethi": {"ethiopic"}, "Geor": {"georgian"}, "Grek": {"greek"},
    "Gujr": {"gujarati"}, "Guru": {"gurmukhi"}, "Hang": {"hangul"}, "Hans": {"cjk"},
    "Hant": {"cjk"}, "Hebr": {"hebrew"}, "Jpan": {"cjk", "kana"}, "Khmr": {"khmer"},
    "Knda": {"kannada"}, "Laoo": {"lao"}, "Latn": set(), "Mlym": {"malayalam"},
    "Mymr": {"myanmar"}, "Orya": {"oriya"}, "Sinh": {"sinhala"}, "Taml": {"tamil"},
    "Telu": {"telugu"}, "Thai": {"thai"}, "Tibt": {"tibetan"},
}


def _scripts_for(tgt: str):
    """Allowed non-Latin blocks for `tgt`, or None if unknown."""
    if tgt in OWN_SCRIPT:
        return OWN_SCRIPT[tgt]
    try:
        nllb = lang(tgt).get("nllb") or ""
    except Exception:
        nllb = ""
    if "_" in nllb:
        tag = nllb.rsplit("_", 1)[1]
        if tag in _NLLB_SCRIPT:
            return _NLLB_SCRIPT[tag]
    return None


def clean_script(text: str, tgt: str) -> str:
    """Remove characters from a script this language does not use. Latin letters, digits and
    punctuation always stay (names, verses, prices), so nothing legitimate is lost."""
    mine = _scripts_for(tgt)
    if mine is None or not text:
        return text
    bad = [(a, b) for name, (a, b) in _BLOCKS.items() if name not in mine]
    out = []
    for ch in text:
        cp = ord(ch)
        if any(a <= cp <= b for a, b in bad):
            continue
        out.append(ch)
    cleaned = re.sub(r"\s{2,}", " ", "".join(out)).strip()
    return cleaned or text      # never turn a line into nothing: a wrong word beats a blank screen

def tidy(text: str, tgt: str) -> str:
    """Script clean-ups for model output that would look wrong on screen."""
    text = clean_script(re.sub(r"\s+", " ", text).strip(), tgt)
    if tgt == "th":
        text = text.replace("ํา", "ำ")          # nikhahit + sara aa -> sara am (ำ)
        # Thai puts spaces between phrases, not words. The model sometimes splits every word
        # ("เปาโล เป็น อัครสาวก"); when the pieces are that short, join them up.
        runs = re.findall(f"[{_THAI}]+", text)
        if len(runs) >= 3 and sum(map(len, runs)) / len(runs) < 8:
            text = re.sub(f"(?<=[{_THAI}]) (?=[{_THAI}])", "", text)
    elif tgt == "lo":
        text = text.replace("ໍາ", "ຳ")
    elif tgt in ("zh", "zh-TW", "ja"):
        # Chinese punctuation is full width ("，" "。"); the model writes the English kind.
        text = re.sub(rf"(?<=[{_CJK}])\s*([,.!?:;])(?!\d)\s*", lambda m: _FULL[m.group(1)], text)
    return text


def exact_phrase(text: str, tgt: str, glossary) -> str | None:
    """A short church phrase said on its own ("Amen."), with the words churches use."""
    exact = glossary.get("exact") if isinstance(glossary, dict) else None
    if not isinstance(exact, dict) or not exact or len(text) > 60:
        return None
    from .church_words import phrase_key
    got = exact.get(phrase_key(text))
    got = got.get(tgt) if isinstance(got, dict) else None
    return got if isinstance(got, str) and got else None


def apply_fixes(text: str, fixes) -> str:
    """Glossary fixes: exact find -> replace on the translated text, e.g. a church word NLLB gets wrong."""
    from .church_words import fix_pairs
    for a, b in fix_pairs(fixes):
        text = text.replace(a, b)
    return text


_DRAFT_END = re.compile(r"[.。!！?？]+$")

# NLLB now and then translates only half of a two-part sentence ("So when we leave this building
# today, let us carry that love into Chiang Mai." came out as just "let us carry that love into
# Chiang Mai" in Chinese). On four Mac runs of the test sermon, whole lines were at least this long
# next to the English (characters), and half lines shorter: zh 0.20+ vs 0.12-0.17, th 0.64+ vs 0.30.
MIN_COVER = {"th": 0.5, "zh": 0.19, "zh-TW": 0.19}


def too_short(src_text: str, out: str, tgt: str) -> bool:
    return len(src_text) >= 30 and len(out) < MIN_COVER.get(tgt, 0) * len(src_text)


def halves(text: str):
    """Split at the comma (or ; :) nearest the middle, with at least 3 words each side; else None."""
    best = None
    for m in re.finditer(r"[,;:]\s+", text):
        left, right = text[: m.start() + 1], text[m.end():]
        if len(left.split()) >= 3 and len(right.split()) >= 3:
            off = abs(len(left) - len(right))
            if best is None or off < best[0]:
                best = (off, [left, right])
    return best[1] if best else None


def join_halves(a: str, b: str, tgt: str) -> str:
    if tgt.startswith("zh"):
        return re.sub(r"[。.，,]+$", "", a) + "，" + b
    return a.rstrip(" .") + " " + b


class EchoTranslator:
    name = "none"
    drafts = False

    def translate(self, text, src, tgt, context=None, glossary=None):
        return text

    def translate_multi(self, text, src, tgts, context=None, glossary=None, keep=None, draft=False):
        return {t: (self.translate(text, src, t, context=context, glossary=glossary), None) for t in tgts}


class NllbTranslator:
    """Also translates while the preacher is still mid-sentence ("drafts"). Each new draft is forced
    to start with the words already on screen (all but the last two pieces), so the projected text
    grows instead of jumping about. EN->TH keeps nearly the same word order, so this costs little."""
    name = "nllb"
    drafts = True
    KEEP_BACK = 2      # pieces at the growing end that a later draft may still change
    LOOSER = 0.12      # the final line keeps the draft's start unless that scores this much worse
    # Paths searched for a finished line (drafts search one). On 150 Bible verses (4 threads, a
    # Linux test machine) beam 4 read best (Thai chrF 44.9, beam 2 43.7, beam 1 43.6) for ~10% more time a line.
    FINAL_BEAM = 4
    SLOW_FINAL = 1.5   # seconds; finished lines slower than this, three in a row, halve the beam

    def __init__(self, model_dir: str | None = None, threads: int = 2, device: str = "cpu", on_status=None,
                 lane: str | None = None, final_beam: int | None = None, nllb_override: str | None = None):
        import ctranslate2
        import tokenizers

        self.final_beam, self._slow = int(final_beam or self.FINAL_BEAM), 0
        self._threads = threads
        if model_dir is None:
            from .models import ensure_model
            model_dir = ensure_model(choose_nllb_repo(override=nllb_override or os.environ.get("RIAH_NLLB"), lane=lane),
                                     "translation model", on_status)
        from .models import ensure_vocabulary
        ensure_vocabulary(model_dir)          # the 1.3B build ships without it (see models.py)
        self.translator = ctranslate2.Translator(model_dir, device=device, compute_type="int8",
                                                 intra_threads=threads, inter_threads=1)
        self.tok = tokenizers.Tokenizer.from_file(os.path.join(model_dir, "tokenizer.json"))
        # Engines for installed language packs, loaded on first use and kept: a church that never
        # picks a pack language pays nothing, and one that does pays once.
        self._packs: dict[str, tuple] = {}

    def _base_engine(self, src):
        """The base model as an engine tuple: (translator, tokenizer, source code)."""
        return (self.translator, self.tok, lang(src)["nllb"])

    def _engine(self, tgt, src):
        """The engine a language is served by: the base model, or an installed pack's model.

        Returns (engine, target_code). An engine is (translator, tokenizer, source code) so the
        pack's own spelling of 'English' and its own tokenizer are used — Sunbird's model was
        taught 'eng', not 'eng_Latn', and feeding it the wrong code silently answers nothing."""
        from .packs import pack_for, code_for, source_code
        pid = pack_for(tgt)
        if pid is None:
            return self._base_engine(src), lang(tgt)["nllb"]
        if pid not in self._packs:
            import ctranslate2
            import tokenizers
            from .packs import pack_dir
            d = pack_dir() / pid
            self._packs[pid] = (ctranslate2.Translator(str(d), device="cpu", compute_type="int8",
                                                       intra_threads=self._threads, inter_threads=1),
                                tokenizers.Tokenizer.from_file(str(d / "tokenizer.json")),
                                source_code(pid))
        return self._packs[pid], code_for(tgt)

    # NLLB now and then gives a fluent but wrong line ("Notice that the verse begins with love." came
    # out as "What is love?"). Its own score drops when that happens: on the test sermon the two bad
    # lines scored -0.84 and -0.90, good lines -0.33 to -0.72. Below DOUBT we translate again with
    # the first letter's case flipped, which changes the model's path, and keep the better score.
    DOUBT = -0.75

    def translate(self, text, src, tgt, context=None, glossary=None):
        return self.translate_multi(text, src, [tgt], glossary=glossary)[tgt][0]

    def _src_pieces(self, eng, text):
        return [eng[2]] + eng[1].encode(text, add_special_tokens=False).tokens + ["</s>"]

    def _run(self, eng, jobs, beam):
        """jobs: (source pieces, target code, forced start). One batch for every language at once."""
        res = eng[0].translate_batch(
            [j[0] for j in jobs], target_prefix=[[j[1]] + list(j[2] or []) for j in jobs],
            beam_size=beam, max_decoding_length=256, repetition_penalty=1.1, no_repeat_ngram_size=4,
            return_scores=True)
        return [(r.scores[0], [p for p in r.hypotheses[0] if p != j[1]]) for r, j in zip(res, jobs)]

    def _pace(self, secs):
        """An old or busy computer: when finished lines keep coming late, search fewer paths, so the
        screen keeps up with the preacher. (4 -> 2 -> 1; a fast Mac never gets here.)"""
        self._slow = self._slow + 1 if secs > self.SLOW_FINAL else 0
        if self._slow >= 3 and self.final_beam > 1:
            self.final_beam, self._slow = self.final_beam // 2, 0

    # A kept start can end the line early: on a Mac run "Nicodemus had questions, and Jesus did not
    # send him away." kept the draft of "Nicodemus had questions," and the Thai stopped there.
    SHORTER = 0.75     # a kept line this much shorter than the fresh one has lost words

    def _keep_wins(self, free, kept, fair):
        """free, kept: the two finished lines (pieces); fair: their scores, None when they're the same."""
        if len(kept) < self.SHORTER * len(free):
            return False
        return fair is None or fair[1] >= fair[0] - self.LOOSER

    def _text(self, eng, pieces, tgt, glossary, draft, src_text=None):
        ids = [i for i in (eng[1].token_to_id(p) for p in pieces) if i is not None]
        out = tidy(eng[1].decode(ids, skip_special_tokens=True), tgt)
        if draft:
            out = _DRAFT_END.sub("", out)       # the sentence isn't over yet
        if src_text and (glossary or {}).get("bible", True):
            out = bible_fix(src_text, out, tgt)  # Bible names as the Thai and Chinese Bibles spell them
        from .church_words import fixes_for
        return apply_fixes(out, fixes_for(glossary, tgt))

    def translate_multi(self, text, src, tgts, context=None, glossary=None, keep=None, draft=False):
        """Returns {target: (text, pieces)}. `keep` maps a target to the pieces already on screen;
        a draft always continues them, a final line continues them unless that reads clearly worse.

        Every language is routed to its own engine — the base model for the 202 it covers, an
        installed pack for the ones the base model was never taught — and the engines are batched
        separately, because two models never share a tokenizer or a source code."""
        fixed = {t: exact_phrase(text, t, glossary) for t in tgts}
        out = {t: (v, None) for t, v in fixed.items() if v}
        tgts = [t for t in tgts if t not in out]
        if not tgts:
            return out
        engs = {t: self._engine(t, src) for t in tgts}
        src_by_eng = {}
        for t in tgts:
            e = engs[t][0]
            if id(e) not in src_by_eng:
                src_by_eng[id(e)] = self._src_pieces(e, text)
        keep = {t: p[: max(0, len(p) - self.KEEP_BACK)] for t, p in (keep or {}).items() if p}
        jobs, slots = [], []          # jobs: (engine, source pieces, target code, forced start)
        for t in tgts:
            eng, code = engs[t]
            src_p = src_by_eng[id(eng)]
            if draft:
                slots.append((t, "draft")); jobs.append((eng, src_p, code, keep.get(t)))
                continue
            slots.append((t, "free")); jobs.append((eng, src_p, code, None))
            if keep.get(t):
                slots.append((t, "kept")); jobs.append((eng, src_p, code, keep[t]))
        got = {}
        t0 = time.perf_counter()
        beam = 1 if draft else self.final_beam
        by_eng = {}
        for i, (eng, src_p, code, forced) in enumerate(jobs):
            by_eng.setdefault(id(eng), (eng, []))[1].append((i, (src_p, code, forced)))
        ran = [None] * len(jobs)
        for eng, lst in by_eng.values():
            res = self._run(eng, [j for _, j in lst], beam)
            for (i, _), r in zip(lst, res):
                ran[i] = r
        if not draft:
            self._pace(time.perf_counter() - t0)
        for (t, kind), r in zip(slots, ran):
            got.setdefault(t, {})[kind] = r
        # A forced start isn't counted in CTranslate2's score, so score both whole lines the same way,
        # on the engine that produced them.
        pairs = [t for t in tgts if not draft and "kept" in got[t] and got[t]["kept"][1] != got[t]["free"][1]]
        fair = {}
        for t in pairs:
            eng, code = engs[t]
            src_p = src_by_eng[id(eng)]
            targets = [[code] + got[t]["free"][1], [code] + got[t]["kept"][1]]
            res = eng[0].score_batch([src_p] * 2, targets)
            means = [sum(r.log_probs) / max(1, len(r.log_probs)) for r in res]
            fair[t] = (means[0], means[1])
        for t in tgts:
            g = got[t]
            if draft:
                score, pieces = g["draft"]
            else:
                score, pieces = g["free"]
                if "kept" in g and self._keep_wins(g["free"][1], g["kept"][1], fair.get(t)):
                    pieces = g["kept"][1]
                elif score < self.DOUBT and text[:1].isalpha():
                    eng, code = engs[t]
                    alt = self._run(eng, [(self._src_pieces(eng, text[0].swapcase() + text[1:]), code, None)],
                                    self.final_beam)[0]
                    if alt[0] > score:
                        score, pieces = alt
            out[t] = (self._text(engs[t][0], pieces, t, glossary, draft, text), pieces)
            if not draft and too_short(text, out[t][0], t):
                out[t] = self._both_halves(text, src, t, glossary) or out[t]
        return out

    def _both_halves(self, text, src, tgt, glossary):
        """A finished line that came out too short: translate each half and join them, on the
        engine that serves the language."""
        eng, code = self._engine(tgt, src)
        parts = halves(text)
        if not parts:
            return None
        ran = self._run(eng, [(self._src_pieces(eng, p), code, None) for p in parts], self.final_beam)
        a, b = (self._text(eng, r[1], tgt, glossary, False, p) for r, p in zip(ran, parts))
        return join_halves(a, b, tgt), ran[0][1] + ran[1][1]


class LlmTranslator:
    """Ollama's local chat API. Nothing leaves the computer unless the URL points somewhere else."""
    name = "llm"
    drafts = False   # too slow to translate mid-sentence

    def translate_multi(self, text, src, tgts, context=None, glossary=None, keep=None, draft=False):
        return {t: (exact_phrase(text, t, glossary) or self.translate(text, src, t, context=context, glossary=glossary),
                    None) for t in tgts}

    def __init__(self, model: str = "qwen3:8b", url: str = "http://127.0.0.1:11434", timeout: float = 20):
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("The LLM URL must use http:// or https://.")
        self.model, self.url, self.timeout = model, url.rstrip("/"), timeout

    def translate(self, text, src, tgt, context=None, glossary=None):
        g = glossary or {}
        S, T = lang(src)["name"], lang(tgt)["name"]
        rules = [
            f"You translate a live church sermon from {S} into {T}. The result is shown as subtitles on the church screen.",
            "Reply with the translation of the NEW line only. No quotes, notes, or explanations.",
            "Use the words churches use (Bible names and terms as in the standard Protestant Bible for that language).",
            "Keep it natural and short enough to read quickly. Keep names as they are.",
        ]
        if g.get("hints"):
            rules.append(f"Names and words that may come up: {g['hints']}")
        bw = bible_words() if g.get("bible", True) else None
        said = bw.hints(text, tgt) if bw else []
        if said:
            rules.append("Spell these the way the Bible does: " + ", ".join(f"{a} = {b}" for a, b in said))
        from .church_words import fixes_for
        fixes = fixes_for(g, tgt)
        for a, b in fixes:
            rules.append(f"Write '{b}', never '{a}'.")
        user = ""
        if context:
            user += "Earlier lines (context only, do not translate):\n" + "\n".join(context[-3:]) + "\n\n"
        user += "NEW line:\n" + text
        body = dict(model=self.model, stream=False, think=False, keep_alive="30m",
                    options=dict(temperature=0.2),
                    messages=[dict(role="system", content="\n".join(rules)), dict(role="user", content=user)])
        req = urllib.request.Request(self.url + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            out = json.loads(r.read().decode())["message"]["content"]
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip().strip('"“”')
        out = tidy(out, tgt)
        if bw:
            out = bw.fix(text, out, tgt)
        return apply_fixes(out, fixes)


def make_translator(kind: str, on_status=None, llm_model=None, llm_url=None, threads=2, lane=None,
                    final_beam=None, nllb_override=None):
    if kind == "none":
        return EchoTranslator()
    if kind == "llm":
        return LlmTranslator(model=llm_model or "qwen3:8b", url=llm_url or "http://127.0.0.1:11434")
    return NllbTranslator(threads=threads, on_status=on_status, lane=lane, final_beam=final_beam,
                          nllb_override=nllb_override)
